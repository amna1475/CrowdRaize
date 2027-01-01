"""PLAT-F07 tests: outbox, dispatch, retries, safety net, Celery wiring."""

import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import pytest
import time_machine
from django.conf import settings
from django.db import connection, transaction
from django.test import Client
from django.utils import timezone

from crowdraise import events
from crowdraise.events import services, testing
from crowdraise.events.models import HandlerRun, OutboxEvent
from crowdraise.events.tasks import dispatch_event
from crowdraise.platform.tests.testapp.models import Note

pytestmark = pytest.mark.django_db


def emit(type: str = "thing.happened", payload: dict[str, Any] | None = None, key: str | None = None) -> OutboxEvent:  # noqa: A002
    with transaction.atomic():
        return events.emit(type, payload or {"id": "1"}, key)


def test_plat_f07_t01_emit_and_dispatch() -> None:
    seen: list[OutboxEvent] = []

    @events.subscribe("thing.happened")
    def handler(event: OutboxEvent) -> None:
        seen.append(event)

    event = emit(payload={"id": "42"})
    assert OutboxEvent.objects.get().status == "pending"
    assert testing.drain() == 1
    assert [e.pk for e in seen] == [event.pk]
    assert seen[0].payload == {"id": "42"}
    stored = OutboxEvent.objects.get()
    assert stored.status == "dispatched" and stored.dispatched_at is not None and stored.attempts == 1
    assert HandlerRun.objects.get().status == "succeeded"


def test_plat_f07_t02_rollback_emits_nothing() -> None:
    calls: list[int] = []
    events.subscribe("thing.happened")(lambda e: calls.append(1))

    class Boom(Exception):
        pass

    with pytest.raises(Boom), transaction.atomic():
        events.emit("thing.happened", {})
        raise Boom
    assert OutboxEvent.objects.count() == 0
    testing.drain()
    assert calls == []


@pytest.mark.django_db(transaction=True)
def test_plat_f07_t03_emit_outside_transaction() -> None:
    with pytest.raises(RuntimeError, match="must run inside a transaction"):
        events.emit("thing.happened", {})
    assert OutboxEvent.objects.count() == 0


def test_plat_f07_t04_dedupe_key() -> None:
    calls: list[str] = []

    @events.subscribe("thing.happened")
    def handler(event: OutboxEvent) -> None:
        calls.append(event.dedupe_key)

    first = emit(key="contract:1:v2")
    second = emit(key="contract:1:v2", payload={"id": "other"})
    assert first.pk == second.pk
    assert OutboxEvent.objects.count() == 1
    testing.drain()
    assert calls == ["contract:1:v2"]
    assert emit().dedupe_key.startswith("thing.happened:")


def test_plat_f07_t05_multiple_handlers_and_wildcard() -> None:
    calls: Counter[str] = Counter()

    @events.subscribe("thing.happened")
    def one(event: OutboxEvent) -> None:
        calls["one"] += 1

    @events.subscribe("thing.happened")
    def two(event: OutboxEvent) -> None:
        calls["two"] += 1

    @events.subscribe("*")
    def every(event: OutboxEvent) -> None:
        calls["every"] += 1

    emit()
    emit("other.happened")
    testing.drain()
    assert calls == {"one": 1, "two": 1, "every": 2}


def test_plat_f07_t06_partial_failure() -> None:
    calls: Counter[str] = Counter()

    @events.subscribe("thing.happened")
    def a(event: OutboxEvent) -> None:
        calls["a"] += 1

    @events.subscribe("thing.happened")
    def b(event: OutboxEvent) -> None:
        calls["b"] += 1
        if calls["b"] == 1:
            raise RuntimeError("flaky")

    event = emit()
    assert testing.drain() == 2  # round 1 fails b, round 2 retries only b
    assert calls == {"a": 1, "b": 2}
    event.refresh_from_db()
    assert event.status == "dispatched" and event.attempts == 2
    assert {r.handler.rsplit(".", 1)[-1]: r.status for r in event.handler_runs.all()} == {
        "a": "succeeded",
        "b": "succeeded",
    }


def test_plat_f07_t07_permanent_failure(json_logs: list[dict[str, Any]]) -> None:
    @events.subscribe("thing.happened")
    def always(event: OutboxEvent) -> None:
        raise RuntimeError("nope")

    event = emit()
    start = timezone.now()
    expected = [10, 30, 90, 270, 810, 1800, 3600]
    with time_machine.travel(start, tick=False):
        for round_number in range(1, 9):
            assert services.dispatch(str(event.pk), only_due=False)
            event.refresh_from_db()
            if round_number <= 7:
                assert event.status == "pending" and event.attempts == round_number
                assert event.available_at - start == timedelta(seconds=expected[round_number - 1])
    assert event.status == "failed" and event.attempts == 8
    run = HandlerRun.objects.get()
    assert (run.status, run.attempts) == ("failed", 8) and "nope" in run.last_error
    failures = [line for line in json_logs if line["event"] == "event.handler_failed"]
    assert len(failures) == 1 and failures[0]["level"] == "error"
    assert failures[0]["event_id"] == str(event.pk) and failures[0]["event_type"] == "thing.happened"
    assert failures[0]["handler"].endswith("always") and "nope" in failures[0]["error"]
    assert not services.dispatch(str(event.pk), only_due=False)  # failed events are never picked up again


def test_plat_f07_retry_not_due_is_skipped() -> None:
    @events.subscribe("thing.happened")
    def flaky(event: OutboxEvent) -> None:
        raise RuntimeError("x")

    event = emit()
    assert services.dispatch(str(event.pk))
    assert not services.dispatch(str(event.pk))  # backoff has not elapsed
    OutboxEvent.objects.update(available_at=timezone.now() - timedelta(seconds=1))
    assert services.dispatch(str(event.pk))


def test_plat_f07_t08_handler_effects_atomic_with_marker() -> None:
    @events.subscribe("thing.happened")
    def writes_then_fails(event: OutboxEvent) -> None:
        Note.objects.create(text="side effect")
        raise RuntimeError("after write")

    event = emit()
    services.dispatch(str(event.pk))
    assert Note.objects.count() == 0
    run = HandlerRun.objects.get()
    assert run.status == "failed" and run.attempts == 1


def test_plat_f07_t09_safety_net() -> None:
    calls: list[str] = []
    events.subscribe("thing.happened")(lambda e: calls.append("ran"))
    old = emit()
    fresh = emit()
    OutboxEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(seconds=61))
    assert services.dispatch_pending() == 1  # the fresh one may still get its on_commit kick
    assert calls == ["ran"]
    assert OutboxEvent.objects.get(pk=old.pk).status == "dispatched"
    assert OutboxEvent.objects.get(pk=fresh.pk).status == "pending"


@pytest.mark.django_db(transaction=True)
def test_plat_f07_t10_concurrent_safety_nets() -> None:
    counts: Counter[str] = Counter()
    lock = threading.Lock()

    @events.subscribe("thing.happened")
    def handler(event: OutboxEvent) -> None:
        time.sleep(0.01)
        with lock:
            counts[str(event.pk)] += 1

    ids = [emit(key=f"k{i}").pk for i in range(20)]
    OutboxEvent.objects.update(created_at=timezone.now() - timedelta(minutes=5))
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            services.dispatch_pending()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors
    assert counts == {str(i): 1 for i in ids}
    assert set(OutboxEvent.objects.values_list("status", flat=True)) == {"dispatched"}


@pytest.mark.parametrize("bad", ["ContractChanged", "contract", "contract.", "Contract.changed", "a.b-c", ""])
def test_plat_f07_t11_bad_type(bad: str) -> None:
    with pytest.raises(ValueError, match="invalid event type"), transaction.atomic():
        events.emit(bad, {})
    with pytest.raises(ValueError):
        events.subscribe(bad)


def test_plat_f07_t12_pii_in_payload() -> None:
    with pytest.raises(ValueError, match="personal data at email"), transaction.atomic():
        events.emit("x.y", {"email": "a@b.com"})
    with pytest.raises(ValueError, match="personal data"), transaction.atomic():
        events.emit("x.y", {"note": "write to a@b.com"})
    with pytest.raises(ValueError, match="JSON-serializable"), transaction.atomic():
        events.emit("x.y", {"x": object()})
    assert OutboxEvent.objects.count() == 0


@pytest.mark.urls("crowdraise.events.tests.urls")
def test_plat_f07_t13_request_id_carried(client: Client, json_logs: list[dict[str, Any]]) -> None:
    from structlog import get_logger

    @events.subscribe("thing.happened")
    def handler(event: OutboxEvent) -> None:
        get_logger("test.handler").info("handled_event")

    response = client.post("/api/v1/test/emit", HTTP_X_REQUEST_ID="rid12345")
    assert response.status_code == 201
    assert OutboxEvent.objects.get().request_id == "rid12345"
    testing.drain()
    lines = [line for line in json_logs if line["event"] == "handled_event"]
    assert len(lines) == 1 and lines[0]["request_id"] == "rid12345"
    from crowdraise.platform.middleware import current_request_id

    assert current_request_id() is None  # the dispatcher did not leak the id


def test_plat_f07_t14_drain_loop_guard() -> None:
    @events.subscribe("loop.again")
    def again(event: OutboxEvent) -> None:
        events.emit("loop.again", {})

    emit("loop.again")
    with pytest.raises(RuntimeError, match="after 50 rounds"):
        testing.drain()


def test_plat_f07_t15_beat_schedule() -> None:
    from celery.schedules import crontab

    from config.celery import app

    app.loader.import_default_modules()  # task discovery is lazy; a worker does this at start-up
    schedule = app.conf.beat_schedule
    assert {entry["task"] for entry in schedule.values()} == {
        "events.dispatch_pending",
        "distributions.process_pnl_reminders",
        "distributions.funding_reminders",
        "distributions.run_pending",
        "distributions.reconcile",
        "advisory.reconcile_index",
        "platform.purge_idempotency",
        "audit.verify_chain_daily",
        "jobs.sweep_stuck",
        "crowdauth.purge_refresh_tokens",
        "startups.form_d_reminders",
        "onboarding.abandon_stale_interviews",
        "onboarding.notify_pending_reviews",
        "onboarding.purge_kyc_images",
        "onboarding.accreditation_expiry",
        "deals.scan_deadlocks",
        "contracts.fire_cooling_off_elapsed",
        "contracts.expire_termination_requests",
        "distributions.process_pnl_reminders",
        "distributions.funding_reminders",
        "distributions.run_pending",
        "distributions.reconcile",
        "funding.open_due_phases",
        "funding.retry_treasury_moves",
        "funding.process_phase_deadlines",
        "integrations.schedule_syncs",
        "integrations.prune_snapshots",
        "integrations.live_refresh_tick",
        "poc.expiry_daily",
        "poc.flush_views",
        "poc.retry_pending_snapshots",
        "poc.sweep_previews",
        "poc.expire_chat_previews",
        "poc.upgrade_idle",
        "poc.upgrade_expire",
        "milestones.escalate_reviews",  # MILE-F03
        "milestones.process_pending_releases",  # MILE-F05
        "milestones.process_reminders",  # MILE-F06
        "milestones.evaluate_completions",  # MILE-F07
        "matching.reconcile_scores",
        "legal.reconcile_envelopes",
    }
    by_task = {entry["task"]: entry["schedule"] for entry in schedule.values()}
    assert by_task["events.dispatch_pending"] == 30.0
    assert by_task["platform.purge_idempotency"] == crontab(hour=2, minute=30)
    assert by_task["audit.verify_chain_daily"] == crontab(hour=3, minute=0)
    assert by_task["jobs.sweep_stuck"] == 300.0
    assert by_task["legal.reconcile_envelopes"] == 900.0
    for task in by_task:
        assert task in app.tasks  # every scheduled name is a registered task


def test_plat_f07_celery_settings() -> None:
    from config.celery import app

    conf = app.conf
    assert conf.task_acks_late is True and conf.task_reject_on_worker_lost is True
    assert conf.worker_prefetch_multiplier == 1
    assert conf.task_serializer == "json" and list(conf.accept_content) == ["json"]
    assert str(conf.timezone) == "UTC"
    assert settings.CELERY_BROKER_URL.endswith("/1") and settings.CELERY_RESULT_BACKEND.endswith("/2")


def test_plat_f07_wrapped_tasks_run() -> None:
    from crowdraise.audit.tasks import verify_chain_daily_task
    from crowdraise.platform.tasks import purge_idempotency

    purge_idempotency()
    assert verify_chain_daily_task() is True


def test_plat_f07_emit_registers_on_commit_dispatch(
    django_capture_on_commit_callbacks: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []
    monkeypatch.setattr(dispatch_event, "delay", lambda event_id: sent.append(event_id))
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        event = emit()
    assert len(callbacks) == 1 and sent == [str(event.pk)]
    with django_capture_on_commit_callbacks(execute=True) as again:
        emit(key=event.dedupe_key)
    assert again == []  # a duplicate emit schedules nothing


def test_plat_f07_event_without_handlers_is_dispatched() -> None:
    emit("nobody.listens")
    testing.drain()
    assert OutboxEvent.objects.get().status == "dispatched"


@pytest.mark.django_db(transaction=True)
def test_plat_f07_t16_real_worker_smoke() -> None:
    from kombu import Connection

    from config.celery import app

    queue = f"smoke-{time.time_ns()}"  # private queue: a Compose worker on the shared one must not take the message
    db_name = connection.settings_dict["NAME"]
    parts = urlsplit(os.environ["DATABASE_URL"])
    env = {
        **os.environ,
        "DATABASE_URL": urlunsplit(parts._replace(path=f"/{db_name}")),
        "DJANGO_TEST_MODELS": "true",
        "CELERY_DEFAULT_QUEUE": queue,
    }
    log = tempfile.TemporaryFile()
    app.conf.update(task_default_queue=queue)
    worker = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "config",
            "worker",
            "-l",
            "warning",
            "--pool=solo",
            "--without-gossip",
            "--without-mingle",
        ],
        cwd=settings.BASE_DIR,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    marker = f"smoke-{time.time_ns()}"
    try:
        event = emit("smoke.happened", {"marker": marker})
        with Connection(settings.CELERY_BROKER_URL) as redis_broker:  # the real broker, not the test memory one
            dispatch_event.apply_async(args=(str(event.pk),), connection=redis_broker)  # type: ignore[call-arg]
        deadline = time.monotonic() + 30  # includes worker start-up
        while time.monotonic() < deadline and not Note.objects.filter(text=marker).exists():
            time.sleep(0.2)
        if not Note.objects.filter(text=marker).exists():
            log.seek(0)
            pytest.fail(f"worker did not process the event:\n{log.read().decode()[-3000:]}")
        event.refresh_from_db()
        assert event.status == "dispatched"
    finally:
        app.conf.update(task_default_queue=settings.CELERY_TASK_DEFAULT_QUEUE)
        worker.terminate()
        worker.wait(timeout=15)
