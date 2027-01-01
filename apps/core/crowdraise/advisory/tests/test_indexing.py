# mypy: ignore-errors
"""ADVS-F02: index records, handlers and tasks (ADVS-T27..T36, T39..T41)."""

import uuid
from datetime import timedelta

import pytest
from celery.schedules import crontab
from django.db import IntegrityError, transaction
from django.utils import timezone

from config.celery import app
from crowdraise.advisory import rag, tasks
from crowdraise.advisory.models import IndexRecord
from crowdraise.advisory.tests.helpers import KINDS, add_artifact, add_context, emit_ready, with_docs
from crowdraise.events.models import OutboxEvent
from crowdraise.matching.tests.factories import make_startup
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers import ProviderError

pytestmark = pytest.mark.django_db
INDEX = "/v1/rag/index"


def sent(fake_ai, path=INDEX):
    return [call["json"] for _, call in fake_ai.calls if call["path"] == path]


def record(**fields):
    startup = fields.pop("startup", None) or make_startup()
    values = {
        "startup": startup,
        "source_type": "context",
        "source_key": "context",
        "source_id": uuid.uuid4(),
        "source_version": 1,
        "collection": f"startup_{startup.pk}",
    }
    return IndexRecord.objects.create(**{**values, **fields})


def source(startup, **over):
    values = {
        "source_type": "context",
        "source_id": getattr(startup, "pk", None),
        "version": 1,
        "title": "Title",
        "text": "Some text",
    }
    return {"startup": startup, **values, **over}


def test_advs_t27_record_constraints():
    row = record()
    with pytest.raises(IntegrityError), transaction.atomic():
        record(startup=row.startup)
    assert row.status == "pending" and set(IndexRecord.Status.values) == {"pending", "indexed", "failed"}
    row.startup.delete()
    assert not IndexRecord.objects.filter(pk=row.pk).exists()


def test_advs_t28_a_new_context_version_is_indexed(indexing, fake_ai):
    startup = make_startup(name="Acme")
    ctx = add_context(startup)
    indexing.drain()
    row = IndexRecord.objects.get(startup=startup)
    assert (row.source_type, row.source_key, row.status) == ("context", "context", "indexed")
    assert (row.source_version, row.source_id, row.chunk_count) == (ctx.version, ctx.pk, 1)
    assert row.indexed_at is not None and row.collection == f"startup_{startup.pk}"
    assert sent(fake_ai) == [
        {
            "collection": f"startup_{startup.pk}",
            "startup_id": str(startup.pk),
            "source_type": "context",
            "source_key": "context",
            "source_id": str(ctx.pk),
            "source_version": 1,
            "title": "Project context v1",
            "text": ctx.markdown,
        }
    ]
    startup.tagline = "Something new"
    startup.save()
    add_context(startup)
    indexing.drain()
    assert IndexRecord.objects.get(startup=startup).source_version == 2
    assert sent(fake_ai)[-1]["title"] == "Project context v2"


def test_advs_t29_ready_documents_are_indexed(indexing):
    startup = make_startup()
    for kind in KINDS:
        emit_ready(add_artifact(startup, kind))
    emit_ready(add_artifact(startup, "deck", version=2, status="failed"))
    indexing.drain()
    rows = {r.source_key: r for r in IndexRecord.objects.filter(startup=startup)}
    assert set(rows) == {f"artifact:{kind}" for kind in KINDS}
    assert {(r.status, r.source_version) for r in rows.values()} == {("indexed", 1)}
    second = add_artifact(startup, "feasibility", version=2)
    emit_ready(second)
    indexing.drain()
    row = IndexRecord.objects.get(startup=startup, source_key="artifact:feasibility")
    assert (row.pk, row.source_id, row.source_version) == (rows["artifact:feasibility"].pk, second.pk, 2)


def test_advs_t31_an_unchanged_source_is_not_indexed_again(indexing, fake_ai):
    startup = make_startup()
    first = indexing.run(rag.index_source, **source(startup))
    before = IndexRecord.objects.values().get(pk=first.pk)
    indexing.run(rag.index_source, **source(startup))
    assert len(indexing.queued) == len(sent(fake_ai)) == 1
    assert IndexRecord.objects.values().get(pk=first.pk) == before
    indexing.run(rag.index_source, **source(startup, text="Changed"))
    assert len(indexing.queued) == 2


def test_advs_t31_an_older_version_never_replaces_a_newer_one(indexing):
    startup = make_startup()
    indexing.run(rag.index_source, **source(startup, version=2))
    indexing.run(rag.index_source, **source(startup, version=1, text="Old"))
    assert IndexRecord.objects.get(startup=startup).source_version == 2 and len(indexing.queued) == 1


def test_advs_t32_only_knowledge_base_documents_are_global(indexing, fake_ai):
    row = indexing.run(rag.index_source, **source(None, source_type="kb_doc", source_id=uuid.uuid4()))
    assert (row.collection, row.startup) == ("kb_global", None)
    assert sent(fake_ai)[0]["startup_id"] is None
    with pytest.raises(ValueError):
        rag.index_source(**source(None, source_type="context", source_id=uuid.uuid4()))


def test_advs_t33_retries_then_fails_then_recovers(indexing, fake_ai, monkeypatch):
    row = record()
    ctx = add_context(row.startup)
    IndexRecord.objects.filter(pk=row.pk).update(source_id=ctx.pk)
    fake_ai.script(INDEX, [ProviderError("down"), ProviderError("down"), ProviderError("down"), ProviderError("down")])
    countdowns = []

    def retry(*, exc, countdown):
        countdowns.append(countdown)
        return exc

    monkeypatch.setattr(tasks.index_source_task, "retry", retry)
    for number in range(4):
        tasks.index_source_task.apply(args=(str(row.pk), 1, "Title", "Text"), retries=number)
        row.refresh_from_db()
        assert row.attempts == number + 1
        assert row.status == ("pending" if number < 3 else "failed")
    assert countdowns == [30, 120, 480]
    assert row.error_code == "ai_unavailable"
    fake_ai.script(INDEX, [{"chunk_count": 2}])
    assert tasks.reconcile_index() == 1
    row.refresh_from_db()
    assert (row.status, row.chunk_count, row.error_code) == ("indexed", 2, "")
    assert sent(fake_ai)[-1]["text"] == ctx.markdown  # read again from its owner


@pytest.mark.parametrize("code", ["validation_error", "embedding_mismatch"])
def test_advs_t34_permanent_errors_fail_at_once(indexing, fake_ai, code):
    fake_ai.script(INDEX, DomainError(code, "No.", 400))
    indexing.run(rag.index_source, **source(make_startup()))
    row = IndexRecord.objects.get()
    assert (row.status, row.error_code, row.attempts) == ("failed", code, 1)
    assert len(sent(fake_ai)) == 1


def test_advs_t35_a_stale_task_does_nothing(fake_ai):
    row = record(source_version=3)
    before = IndexRecord.objects.values().get(pk=row.pk)
    tasks.index_source_task.apply(args=(str(row.pk), 2, "Title", "Text"))
    assert sent(fake_ai) == [] and IndexRecord.objects.values().get(pk=row.pk) == before


def test_advs_t36_reconcile(indexing, json_logs):
    entry = app.conf.beat_schedule["advisory-reconcile-index"]
    assert (entry["task"], entry["schedule"]) == ("advisory.reconcile_index", crontab(hour=4, minute=45))
    assert str(app.conf.timezone) == "UTC"
    indexing.execute = False
    old = timezone.now() - timedelta(minutes=16)
    stuck, fresh, retry, given_up, done = (record() for _ in range(5))
    IndexRecord.objects.filter(pk=stuck.pk).update(updated_at=old)
    IndexRecord.objects.filter(pk=retry.pk).update(status="failed", attempts=5)
    IndexRecord.objects.filter(pk=given_up.pk).update(status="failed", attempts=6)
    IndexRecord.objects.filter(pk=done.pk).update(status="indexed", updated_at=old)
    assert tasks.reconcile_index() == 2
    assert {args[0] for args in indexing.queued} == {str(stuck.pk), str(retry.pk)}
    line = next(line for line in json_logs if line["event"] == "advisory.index_failed_total")
    assert (line["count"], line["level"]) == (2, "warning")


def test_advs_t39_deleting_is_idempotent(indexing, fake_ai):
    startup = with_docs()
    indexing.drain()
    fake_ai.calls.clear()
    for _ in range(2):
        rag.delete_source("artifact", None, startup, source_key="artifact:deck")
    assert not IndexRecord.objects.filter(startup=startup, source_key="artifact:deck").exists()
    assert IndexRecord.objects.filter(startup=startup).count() == 4
    for _ in range(2):
        rag.delete_startup(startup)
    assert not IndexRecord.objects.filter(startup=startup).exists()
    one = {"collection": f"startup_{startup.pk}", "source_key": "artifact:deck", "drop_collection": False}
    whole = {"collection": f"startup_{startup.pk}", "source_key": None, "drop_collection": True}
    assert sent(fake_ai, "/v1/rag/delete") == [one, one, whole, whole]


def test_advs_t40_a_replayed_event_has_one_effect(indexing):
    add_context(make_startup())
    indexing.drain()
    event = OutboxEvent.objects.get(type="context.versioned")
    event.handler_runs.all().delete()  # delivered again from the start
    OutboxEvent.objects.filter(pk=event.pk).update(status="pending")
    indexing.drain()
    assert len(indexing.queued) == 1 and IndexRecord.objects.count() == 1


def test_advs_t41_log_line(indexing, json_logs):
    startup = make_startup()
    indexing.run(rag.index_source, **source(startup, text="zebra words", version=4))
    line = next(line for line in json_logs if line["event"] == "advisory.indexed")
    assert (line["startup_id"], line["source_key"], line["version"]) == (str(startup.pk), "context", 4)
    assert line["chunks"] == 1 and line["ms"] >= 0
    assert "zebra" not in str(json_logs)
