"""The audit lock is the last lock a transaction takes, so it can never be part of a deadlock.

`record` only queues an entry; the entries are appended just before COMMIT. Holding the audit lock from the first
`record` until commit deadlocked with any transaction that took the same row lock before it recorded.
"""

import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import pytest
from django.db import DatabaseError, connection, connections, transaction

from crowdraise import deals
from crowdraise.accounts.models import User
from crowdraise.audit import services
from crowdraise.audit.models import AuditLog
from crowdraise.auth.tests.factories import UserFactory, mfa_family
from crowdraise.contracts import services as contracts
from crowdraise.contracts.models import Contract
from crowdraise.contracts.tests.helpers import agreed_deal
from crowdraise.contracts.transitions import Actor
from crowdraise.deals import messages
from crowdraise.deals.models import Deal, DealStatus, SenderKind

pytestmark = pytest.mark.django_db(transaction=True)


def add(target: object = 1) -> AuditLog:
    return services.record(actor=None, action="lock.test", target_type="thing", target_id=target)


def in_thread(pool: ThreadPoolExecutor, work: Callable[[], Any]) -> Future[Any]:
    def run() -> Any:
        try:
            return work()
        finally:
            connections.close_all()

    return pool.submit(run)


def wait_until_another_connection_is_blocked() -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_locks WHERE NOT granted")
            if cursor.fetchone()[0]:
                return
        time.sleep(0.02)
    pytest.fail("the other transaction never waited for a lock")


def chain() -> list[str]:
    result = services.verify()
    assert result.valid and result.checked == AuditLog.objects.count()
    return list(AuditLog.objects.order_by("seq").values_list("target_id", flat=True))


def test_recording_does_not_block_other_transactions() -> None:
    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        add("first recorded")
        in_thread(pool, lambda: add("first committed")).result(timeout=10)
    assert chain() == ["first committed", "first recorded"]


def test_record_then_lock_does_not_deadlock_with_lock_then_record() -> None:
    user = UserFactory()
    recorded, locked = threading.Event(), threading.Event()

    def record_then_lock() -> None:
        with transaction.atomic():
            add("record then lock")
            recorded.set()
            assert locked.wait(10)
            User.objects.select_for_update(no_key=True).get(pk=user.pk)

    def lock_then_record() -> None:
        assert recorded.wait(10)
        with transaction.atomic():
            User.objects.select_for_update(no_key=True).get(pk=user.pk)
            locked.set()
            wait_until_another_connection_is_blocked()
            add("lock then record")

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [in_thread(pool, record_then_lock), in_thread(pool, lock_then_record)]
        for future in futures:
            future.result(timeout=30)
    assert chain() == ["lock then record", "record then lock"]


def test_foreign_keys_are_checked_before_the_audit_lock_is_taken() -> None:
    """Even a plain FOR UPDATE on a referenced row, as DELETE takes, cannot deadlock with a committing transaction."""
    user = UserFactory()

    def insert_a_reference() -> None:
        with transaction.atomic():
            mfa_family(user)
            add("reference")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            User.objects.select_for_update().get(pk=user.pk)
            future = in_thread(pool, insert_a_reference)
            wait_until_another_connection_is_blocked()  # its foreign-key check needs the user row
            add("row lock")
        future.result(timeout=30)
    assert chain() == ["row lock", "reference"]


def test_a_signed_contract_does_not_deadlock_with_a_deal_message(monkeypatch: pytest.MonkeyPatch) -> None:
    deal = agreed_deal()
    contract = Contract.objects.filter(deal=deal).first() or contracts.create_from_deal(deal, actor=None)
    Contract.objects.filter(pk=contract.pk).update(status="PENDING_SIGNATURES")
    Deal.objects.filter(pk=deal.pk).update(status=DealStatus.CONTRACTING)
    real = deals.mark_contracted
    futures: list[Future[Any]] = []

    with ThreadPoolExecutor(max_workers=1) as pool:

        def mark_contracted(*args: Any) -> Any:
            """The transition has recorded by now, and is about to lock the deal. Let a message lock it first."""
            futures.append(
                in_thread(
                    pool,
                    lambda: messages.append(deal.pk, sender=deal.investor, sender_kind=SenderKind.INVESTOR, body="hi"),
                )
            )
            deadline = time.monotonic() + 10
            while not futures[0].done() and time.monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
                    if cursor.fetchone()[0]:
                        break
                time.sleep(0.02)
            return real(*args)

        monkeypatch.setattr(deals, "mark_contracted", mark_contracted)
        contracts.transition(
            contract.pk, "envelope_completed", actor=Actor.webhook("signature"), payload={"envelope_id": "t"}
        )
        futures[0].result(timeout=30)
    deal.refresh_from_db()
    assert deal.status == DealStatus.CONTRACTED
    assert services.verify().valid


def test_a_rolled_back_savepoint_drops_only_its_own_entries() -> None:
    class Undo(Exception):
        pass

    with transaction.atomic():
        add("before")
        with pytest.raises(Undo), transaction.atomic():
            add("undone")
            with transaction.atomic():
                add("undone, nested")
            raise Undo
        with transaction.atomic():
            add("nested")
        add("after")
    assert chain() == ["before", "nested", "after"]


def test_a_failed_append_rolls_back_the_change_it_describes(monkeypatch: pytest.MonkeyPatch) -> None:
    user = UserFactory(full_name="Before")
    for error in (DatabaseError("append failed"), RuntimeError("append failed")):

        def fail(*args: Any, error: Exception = error, **kwargs: Any) -> str:
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(services, "compute_hash", fail)
            with pytest.raises(type(error), match="append failed"), transaction.atomic():
                User.objects.filter(pk=user.pk).update(full_name="After")
                add()
        user.refresh_from_db()
        assert user.full_name == "Before"
        assert chain() == []
    add("the connection still works")
    assert chain() == ["the connection still works"]


def test_entries_are_visible_to_commit_callbacks_and_numbered_after_commit() -> None:
    seen: list[int] = []
    with transaction.atomic():
        transaction.on_commit(lambda: seen.append(AuditLog.objects.count()))
        row = add()
    assert seen == [1]
    assert row.seq == 1 and row.hash == AuditLog.objects.get().hash


def test_without_the_audit_database_backend_entries_are_appended_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A misconfigured ENGINE must never lose an entry."""
    monkeypatch.setattr(type(connections["default"]), "appends_audit_at_commit", False, raising=False)
    with transaction.atomic():
        assert add().seq == 1
        assert AuditLog.objects.count() == 1
