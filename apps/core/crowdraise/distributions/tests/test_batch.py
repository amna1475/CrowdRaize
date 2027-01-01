# mypy: ignore-errors
"""DIST-F06: batch transfers, retries and completion (DIST-T51 … T64)."""

from datetime import timedelta
from typing import Any

import pytest

from crowdraise.audit.models import AuditLog
from crowdraise.contracts.models import Contract
from crowdraise.distributions import batch, payout_holds
from crowdraise.distributions.models import DistributionAllocation, PayoutHold
from crowdraise.events.models import OutboxEvent
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest
from crowdraise.ledger import services as ledger
from crowdraise.ledger.models import JournalEntry
from crowdraise.milestones import payouts
from crowdraise.milestones.models import Payout, PayoutAccount
from crowdraise.notifications.models import Notification
from crowdraise.payments.testing import fake_payments
from crowdraise.platform.errors import DomainError

from .support import (
    NOW,
    admin,
    allocation,
    api,
    at,
    computed,
    drain,
    funded,
    notifications_for,
    post,
    refreshed,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

DECIDE = "Checked the bank statements."


@pytest.fixture
def pair(dcc: Any) -> Any:
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        yield distribution, one, two


def onboard(dcc: Any, user: Any) -> PayoutAccount:
    with dcc(execute=True):
        payouts.start_onboarding(user)
    drain(dcc)
    return PayoutAccount.objects.get(user=user)


def onboard_all(dcc: Any, *contracts: Contract) -> None:
    for contract in contracts:
        onboard(dcc, contract.investor)


def run(dcc: Any, fn: Any, *args: Any, **kw: Any) -> Any:
    with dcc(execute=True):
        result = fn(*args, **kw)
    drain(dcc)
    return result


def transfers() -> list[dict]:
    """Transfers the provider really made."""
    from crowdraise.payments.state import FakeState

    state = FakeState()
    calls = [c for c in state.items("calls") if c["method"] == "transfer_from_platform"]
    keys = {c["kwargs"]["idempotency_key"] for c in calls}
    docs = [state.get("idem", key) for key in keys]
    return [d["result"]["data"] for d in docs if d and d["result"]["data"]["status"] == "succeeded"]


def clearing(distribution: Any) -> int:
    return ledger.balance(ledger.account("distribution_clearing", ("distribution", distribution.pk), "USD"))


def out_entries() -> int:
    return JournalEntry.objects.filter(kind="transfer_out").count()


def statuses(distribution: Any) -> list[str]:
    return list(distribution.allocations.order_by("created_at", "id").values_list("status", flat=True))


def moves(contract: Contract) -> int:
    return OutboxEvent.objects.filter(
        type="contract.state_changed", payload__contract_id=str(contract.pk), payload__event="distribution_completed"
    ).count()


def test_dist_t51_two_investors_are_paid_and_it_completes(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    funded(dcc, distribution)

    distribution = refreshed(distribution)
    assert distribution.status == "completed" and distribution.completed_at
    assert statuses(distribution) == ["sent", "sent"]
    assert sum(t["destination"] is not None for t in transfers()) == 2
    assert out_entries() == 2 and clearing(distribution) == 0
    bank = Payout.objects.filter(source="distribution")
    assert sorted(p.amount_minor for p in bank) == sorted(a.amount_minor for a in distribution.allocations.all())
    assert sum(p.amount_minor for p in bank) == distribution.distributable_minor
    assert {p.status for p in bank} == {"sent"}


def test_dist_t52_replays_and_repeated_runs_transfer_once(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    funded(dcc, distribution)
    for _ in range(3):
        run(dcc, batch.run, distribution.pk)
        run(dcc, batch.send, allocation(one).pk)
    from crowdraise.distributions.events import pay_funded

    run(dcc, pay_funded, OutboxEvent.objects.get(type="distribution.funded"))
    assert len(transfers()) == 2 and out_entries() == 2
    assert Payout.objects.filter(source="distribution").count() == 2


def test_dist_t52_a_claimed_allocation_is_not_sent_again(dcc: Any, pair: Any) -> None:
    """A second worker finds the claim (no error yet) and leaves it alone."""
    distribution, one, two = pair
    funded(dcc, distribution)  # nobody onboarded: both wait
    row = allocation(one)
    DistributionAllocation.objects.filter(pk=row.pk).update(transfer_started_at=NOW + timedelta(days=1))
    onboard(dcc, one.investor)
    assert run(dcc, batch.send, row.pk) is False
    assert refreshed(row).status == "pending" and not transfers()
    with pytest.raises(DomainError):
        payout_holds.create(scope="distribution_allocation", target_id=row.pk, source="admin", reason="stop it now")


def test_dist_t53_one_failure_is_retried_automatically(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    fake_payments.fail_next("transfer_from_platform", times=1)
    funded(dcc, distribution)
    assert refreshed(distribution).status == "completed"
    assert len(transfers()) == 2 and not MoneyRetryRequest.objects.exists()


def test_dist_t54_t55_two_failures_then_an_admin_confirms(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    admin(["monitoring"])
    onboard_all(dcc, one, two)
    fake_payments.fail_next("transfer_from_platform", times=3)  # both first tries, then one retry
    funded(dcc, distribution)

    distribution = refreshed(distribution)
    assert distribution.status == "partially_failed"
    assert sorted(statuses(distribution)) == ["failed", "sent"]
    request = MoneyRetryRequest.objects.get()
    assert (request.kind, request.ref_type) == ("transfer", "distribution_allocation")
    assert Notification.objects.filter(type="transfer.failed").exists()
    assert len(transfers()) == 1 and out_entries() == 1
    assert moves(one) == 0 and moves(two) == 0

    run(dcc, retries.confirm, request, actor=admin(["payouts", "monitoring"]), reason=DECIDE)
    distribution = refreshed(distribution)
    assert distribution.status == "completed" and statuses(distribution) == ["sent", "sent"]
    assert len(transfers()) == 2 and out_entries() == 2 and clearing(distribution) == 0
    assert moves(one) == 1 and moves(two) == 1


def test_dist_t56_a_lost_answer_reuses_the_key(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    fake_payments.fail_after("transfer_from_platform")
    funded(dcc, distribution)
    distribution = refreshed(distribution)
    assert distribution.status == "completed"
    assert len(transfers()) == 2 and out_entries() == 2 and clearing(distribution) == 0
    assert {r.key_version for r in distribution.allocations.all()} == {0}


def test_dist_t57_waits_for_a_payout_account_then_pays(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard(dcc, one.investor)
    funded(dcc, distribution)

    waiting = allocation(two)
    assert (waiting.status, waiting.waiting_reason) == ("pending", "no_active_payout_account")
    assert refreshed(distribution).status == "executing" and clearing(distribution) == waiting.amount_minor
    for _ in range(3):
        run(dcc, batch.run_pending)
    assert len(notifications_for(two.investor, "payout_account.needed")) == 1

    onboard(dcc, two.investor)  # `payout_account.activated` runs the batch
    assert allocation(two).status == "sent" and refreshed(distribution).status == "completed"
    assert clearing(distribution) == 0


def test_dist_t58_t59_t60_a_challenge_holds_only_its_allocation(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    held = allocation(two)
    run(
        dcc,
        payout_holds.create,
        scope="distribution_allocation",
        target_id=held.pk,
        source="investor_challenge",
        reason="The revenue looks wrong to me.",
    )
    funded(dcc, distribution)

    distribution = refreshed(distribution)
    assert distribution.status == "completed"
    assert allocation(one).status == "sent" and allocation(two).status == "held"
    assert clearing(distribution) == held.amount_minor
    assert moves(one) == 1 and moves(two) == 0

    run(dcc, payout_holds.release, PayoutHold.objects.get(), actor=admin(["payouts"]), reason=DECIDE)
    assert allocation(two).status == "sent" and refreshed(distribution).status == "completed"
    assert clearing(distribution) == 0 and len(transfers()) == 2
    assert moves(one) == 1 and moves(two) == 1
    event = OutboxEvent.objects.filter(type="contract.state_changed", payload__event="distribution_completed").first()
    assert event is not None


@pytest.mark.parametrize("state", ["COMPLETED", "DISPUTED"])
def test_dist_t61_a_contract_no_longer_active_is_paid_but_not_moved(dcc: Any, pair: Any, state: str) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    Contract.objects.filter(pk=two.pk).update(status=state)
    funded(dcc, distribution)
    assert allocation(two).status == "sent" and refreshed(distribution).status == "completed"
    assert moves(one) == 1 and moves(two) == 0
    skipped = AuditLog.objects.get(action="distribution.transition_skipped")
    assert str(skipped.target_id) == str(two.pk)


def test_dist_t62_both_sides_are_told(dcc: Any, pair: Any, monkeypatch: Any) -> None:
    from crowdraise.dashboards import push

    distribution, one, two = pair
    onboard_all(dcc, one, two)
    pushed: list[tuple[set, tuple]] = []
    real = push.invalidate

    def record(users: Any, sections: Any) -> None:
        pushed.append((set(users), tuple(sections)))
        real(users, sections)

    monkeypatch.setattr(push, "invalidate", record)
    funded(dcc, distribution)
    everyone = {distribution.startup.owner_id, one.investor_id, two.investor_id}
    assert (everyone, ("metrics", "investments", "activity")) in pushed
    for user, side in ((distribution.startup.owner, "founder"), (one.investor, "investor")):
        response = api(user).get(f"/api/v1/dashboards/{side}")
        assert response.status_code == 200 and str(distribution.pk) in response.content.decode(), side
    assert api(one.investor).get("/api/v1/dashboards/investor").json()["metrics"]["total_returns"] == {"USD": 50_000}
    assert OutboxEvent.objects.filter(type="distribution.completed").count() == 1
    for user in (distribution.startup.owner, one.investor, two.investor):
        assert len(notifications_for(user, "distribution.completed")) == 1


def test_dist_t63_investor_account_hold_and_paid_payout(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    investor = one.investor
    response = post(dcc, investor, "/payouts/onboarding", {}, key="new")
    assert response.status_code == 200, response.content
    assert api(investor).get("/api/v1/payouts/account").status_code == 200
    onboard(dcc, two.investor)

    account = PayoutAccount.objects.get(user=investor)
    with dcc(execute=True):
        assert (
            fake_payments.simulate_account_updated(
                account.provider_account_id, external_account_id="ba_new"
            ).delivered_status
            == 200
        )
    drain(dcc)
    assert len(notifications_for(investor, "payout_account.changed")) == 1
    assert not notifications_for(distribution.startup.owner, "payout_account.changed")

    funded(dcc, distribution)
    assert allocation(one).waiting_reason == "payout_account_change_hold"
    assert allocation(two).status == "sent"

    with at(NOW + timedelta(days=5)):
        run(dcc, batch.run_pending)
        assert allocation(one).status == "sent"
        entries = JournalEntry.objects.count()
        payout = Payout.objects.get(source="distribution", source_id=allocation(one).pk)
        with dcc(execute=True):
            assert fake_payments.simulate_payout_paid(payout.provider_ref).delivered_status == 200
        drain(dcc)
        assert refreshed(payout).status == "paid" and payout.journal_entry is None
        assert JournalEntry.objects.count() == entries


def test_dist_admin_retry_is_not_possible_while_on_hold_for_the_user(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    onboard_all(dcc, one, two)
    fake_payments.fail_next("transfer_from_platform", times=3)  # both first tries, then one retry
    funded(dcc, distribution)
    failed = distribution.allocations.get(status="failed")
    run(
        dcc,
        payout_holds.create,
        scope="user",
        target_id=failed.investor_id,
        source="admin",
        reason="Account under review.",
    )
    assert run(dcc, batch.send, failed.pk, automatic=False) is False
    assert refreshed(failed).status == "failed" and len(transfers()) == 1


@pytest.mark.parametrize("released_later", [False, True])
def test_dist_a_refused_transition_keeps_the_payment(
    dcc: Any, pair: Any, monkeypatch: Any, released_later: bool
) -> None:
    """The money has moved: a contract that refuses `distribution_completed` must not undo the record of it."""
    from crowdraise.contracts import services as contract_services

    distribution, one, two = pair
    onboard_all(dcc, one, two)
    if released_later:
        run(
            dcc,
            payout_holds.create,
            scope="distribution_allocation",
            target_id=allocation(two).pk,
            source="admin",
            reason="Please check this.",
        )
    real = contract_services.transition

    def refuse(contract_id: Any, event: str, **kw: Any) -> Any:
        if event == "distribution_completed" and contract_id == two.pk:
            raise DomainError("illegal_transition", "Refused.", 409)
        return real(contract_id, event, **kw)

    monkeypatch.setattr(contract_services, "transition", refuse)
    funded(dcc, distribution)
    if released_later:
        run(dcc, payout_holds.release, PayoutHold.objects.get(), actor=admin(["payouts"]), reason=DECIDE)

    assert statuses(distribution) == ["sent", "sent"]
    assert refreshed(distribution).status == "completed"
    assert out_entries() == 2 and clearing(distribution) == 0
    assert moves(one) == 1 and moves(two) == 0
    skipped = AuditLog.objects.get(action="distribution.transition_skipped")
    assert skipped.data["code"] == "illegal_transition"


def test_dist_a_blocked_bank_payout_is_sent_by_the_sweep(dcc: Any, pair: Any, monkeypatch: Any) -> None:
    """The transfer went through, then the investor's bank changed before the payout: MILE's sweep finishes it."""
    from crowdraise.milestones import releases

    distribution, one, two = pair
    onboard_all(dcc, one, two)
    real = payouts.enqueue_send
    monkeypatch.setattr(payouts, "enqueue_send", lambda *a, **kw: None)
    funded(dcc, distribution)
    monkeypatch.setattr(payouts, "enqueue_send", real)
    account = PayoutAccount.objects.get(user=one.investor)
    with dcc(execute=True):
        fake_payments.simulate_account_updated(account.provider_account_id, external_account_id="ba_new")
    drain(dcc)

    payout = Payout.objects.get(source="distribution", recipient=one.investor)
    run(dcc, releases.process_pending)
    assert refreshed(payout).status == "pending" and payout.waiting_reason == "payout_account_change_hold"
    with at(NOW + timedelta(days=5)):
        run(dcc, releases.process_pending)
        assert refreshed(payout).status == "sent"


@pytest.mark.django_db(transaction=True)
def test_dist_t52_concurrent_batches_transfer_each_allocation_once(dcc: Any) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connections

    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        funded(dcc, distribution)  # both wait for a payout account
        real = batch.run_for_investor
        batch.run_for_investor = lambda user_id: None  # keep onboarding from paying them first
        try:
            onboard_all(dcc, one, two)
        finally:
            batch.run_for_investor = real
        assert statuses(distribution) == ["pending", "pending"]
        barrier = Barrier(8)

        def worker() -> None:
            try:
                barrier.wait(timeout=20)
                batch.run(distribution.pk)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=8) as pool:
            for future in [pool.submit(worker) for _ in range(8)]:
                future.result(timeout=90)
        drain(dcc)

    from crowdraise.payments.state import FakeState

    made = [c for c in FakeState().items("calls") if c["method"] == "transfer_from_platform"]
    assert len(made) == 2 and len(transfers()) == 2
    assert statuses(distribution) == ["sent", "sent"] and out_entries() == 2
    assert Payout.objects.filter(source="distribution").count() == 2
    assert refreshed(distribution).status == "completed" and clearing(distribution) == 0
    assert moves(one) == 1 and moves(two) == 1
