# mypy: ignore-errors
"""DIST-T51 … DIST-T64: sending the money and completing (F06)."""

import threading
from datetime import timedelta

import pytest
from django.db import connection

from crowdraise import ledger
from crowdraise.audit.models import AuditLog
from crowdraise.contracts.models import Contract, ContractTransition
from crowdraise.distributions import batch, payout_holds
from crowdraise.distributions.models import DistributionAllocation
from crowdraise.distributions.tests.support import (
    API,
    WHY,
    admin,
    api,
    challenge,
    computed,
    drain,
    entitled_contract,
    funded,
    hold_of,
    notifications_for,
    onboarded,
    provider_calls,
    released,
    rows,
    run_batch,
    run_daily,
    startup_of,
)
from crowdraise.events.models import OutboxEvent
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest
from crowdraise.ledger.models import JournalEntry
from crowdraise.milestones.models import Payout, PayoutAccount
from crowdraise.payments.fake import FakePaymentProvider
from crowdraise.payments.testing import _state, fake_payments
from crowdraise.platform.providers import ProviderError

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _clearing(dist):
    return ledger.balance(ledger.account("distribution_clearing", ("distribution", dist.pk)))


def _moved(dist):
    """Money the provider really sent for this distribution: (transfers, total)."""
    out = [
        t
        for i in range(1, 60)
        if (t := _state().get("transfers", f"tr_{i}")) and t["transfer_group"] == dist.transfer_group
    ]
    return len(out), sum(t["amount"] for t in out)


def test_dist_t51_both_paid(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, onboard=True), run=True)
    assert dist.status == "completed" and dist.completed_at
    assert {r.status for r in rows(dist)} == {"sent"} and all(r.transfer_ref for r in rows(dist))
    assert _moved(dist) == (2, 75_000) and _clearing(dist) == 0
    keys = {c["idempotency_key"] for c in provider_calls("transfer_from_platform")}
    assert keys == {f"dist:{dist.pk}:{r.pk}" for r in rows(dist)}
    assert Payout.objects.filter(source="distribution", status="sent").count() == 2
    for person in (dist.startup.owner, *(r.investor for r in rows(dist))):
        assert notifications_for(person, "distribution.completed").count() == 1


@pytest.mark.django_db(transaction=True)
def test_dist_t52_replayed_and_concurrent(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    errors = []

    def work():
        try:
            batch.run(dist.pk)
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    drain(dcc)
    run_batch(dcc, dist)
    assert _moved(dist) == (2, 75_000)
    assert JournalEntry.objects.filter(kind="transfer_out").count() == 2
    assert dist.status == "completed" and _clearing(dist) == 0


def test_dist_t53_one_failure_retries_itself(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    fake_payments.fail_next("transfer_from_platform")
    run_batch(dcc, dist)
    assert dist.status == "completed" and _moved(dist) == (2, 75_000)
    assert not MoneyRetryRequest.objects.exists()
    keys = [c["idempotency_key"] for c in provider_calls("transfer_from_platform")]
    assert len(keys) == 3 and len(set(keys)) == 2  # an unclear answer keeps its key


def _twice_failed(dcc, clock):
    """Both first attempts fail, then the first row's own retry; the second row's retry works."""
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    fake_payments.fail_next("transfer_from_platform", times=3)
    return run_batch(dcc, dist)


def test_dist_t54_two_failures_ask_an_admin(dcc, clock):
    boss = admin(["monitoring"])
    dist = _twice_failed(dcc, clock)
    assert dist.status == "partially_failed"
    assert sorted(r.status for r in rows(dist)) == ["failed", "sent"]
    request = MoneyRetryRequest.objects.get()
    assert (request.kind, request.ref_type) == ("transfer", "distribution_allocation")
    assert notifications_for(boss, "transfer.failed").count() == 1


def test_dist_t55_admin_confirms(dcc, clock):
    dist = _twice_failed(dcc, clock)
    with dcc(execute=True):
        retries.confirm(MoneyRetryRequest.objects.get(), actor=admin(["payouts"]), reason=WHY)
    drain(dcc)
    dist.refresh_from_db()
    assert dist.status == "completed" and _moved(dist) == (2, 75_000) and _clearing(dist) == 0


def test_dist_t55_confirmed_attempt_fails_again(dcc, clock):
    dist = _twice_failed(dcc, clock)
    fake_payments.fail_next("transfer_from_platform", error="bank_offline")
    with dcc(execute=True):
        retries.confirm(MoneyRetryRequest.objects.get(), actor=admin(["payouts"]), reason=WHY)
    drain(dcc)
    dist.refresh_from_db()
    again = MoneyRetryRequest.objects.get(status="awaiting_confirmation")
    assert dist.status == "partially_failed" and again.error == "bank_offline"


def test_dist_t56_lost_answer(dcc, clock, monkeypatch):
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    real, lost = FakePaymentProvider.transfer_from_platform, []

    def flaky(self, **kwargs):
        result = real(self, **kwargs)
        if not lost:
            lost.append(result.id)
            raise ProviderError("timeout")  # the money moved, the answer did not arrive
        return result

    monkeypatch.setattr(FakePaymentProvider, "transfer_from_platform", flaky)
    run_batch(dcc, dist)
    assert dist.status == "completed" and lost and _moved(dist) == (2, 75_000)


def test_dist_definite_failure_uses_a_new_key(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, 1, onboard=True))
    fake_payments.inject_balance_error("USD", -10_000_000_000)
    run_batch(dcc, dist)
    [row] = rows(dist)
    assert (row.status, row.last_error, row.key_version, row.transfer_started_at) == (
        "failed",
        "insufficient_funds",
        2,
        None,
    )
    fake_payments.inject_balance_error("USD", 10_000_000_000)
    with dcc(execute=True):
        retries.confirm(MoneyRetryRequest.objects.get(), actor=admin(["payouts"]), reason=WHY)
    assert provider_calls("transfer_from_platform")[-1]["idempotency_key"].endswith("#r2")
    assert _moved(dist) == (1, 50_000)


def test_dist_t57_no_payout_account(dcc, clock):
    dist = computed(dcc, clock)
    a, b = rows(dist)
    onboarded(dcc, a.investor)
    funded(dcc, dist, run=True)
    b.refresh_from_db()
    assert (b.status, b.waiting_reason, dist.status) == ("pending", "no_active_payout_account", "executing")
    start = dist.funded_at
    for days, notices in ((0, 1), (1, 1), (6, 1), (8, 2)):
        clock.move_to(start + timedelta(days=days, minutes=5))
        run_daily(dcc)
        assert notifications_for(b.investor, "payout_account.needed").count() == notices
    onboarded(dcc, b.investor)
    b.refresh_from_db()
    dist.refresh_from_db()
    assert b.status == "sent" and dist.status == "completed"


def test_dist_t58_t59_challenged_then_released(dcc, clock):
    dist = computed(dcc, clock, onboard=True)
    a, b = rows(dist)
    challenge(dcc, a)
    funded(dcc, dist, run=True)
    a.refresh_from_db()
    b.refresh_from_db()
    assert (a.status, b.status, dist.status) == ("held", "sent", "completed")
    assert not ContractTransition.objects.filter(contract=a.contract, event="distribution_completed").exists()
    with dcc(execute=True):
        payout_holds.release(hold_of(a), actor=admin(["payouts"]), reason=WHY)
    drain(dcc)
    a.refresh_from_db()
    dist.refresh_from_db()
    assert a.status == "sent" and dist.status == "completed" and _clearing(dist) == 0
    assert ContractTransition.objects.filter(contract=a.contract, event="distribution_completed").count() == 1
    assert notifications_for(a.investor, "distribution.completed").count() == 1


def test_dist_t60_transitions(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, onboard=True), run=True)
    run_batch(dcc, dist)
    for row in rows(dist):
        [step] = ContractTransition.objects.filter(contract=row.contract, event="distribution_completed")
        event = OutboxEvent.objects.get(dedupe_key=f"contract:{row.contract_id}:sv{step.status_version}")
        assert event.payload["payload"] == {"distribution_id": str(dist.pk)} and step.to_status == "ACTIVE"


@pytest.mark.parametrize("status", ["DISPUTED", "COMPLETED"])
def test_dist_t61_contract_moved_on(dcc, clock, status):
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    a = rows(dist)[0]
    Contract.objects.filter(pk=a.contract_id).update(status=status)
    run_batch(dcc, dist)
    a.refresh_from_db()
    assert a.status == "sent" and dist.status == "completed"
    assert not ContractTransition.objects.filter(contract=a.contract, event="distribution_completed").exists()
    assert AuditLog.objects.filter(action="distribution.transition_skipped", target_id=str(a.contract_id)).count() == 1


def test_dist_t62_dashboards(dcc, clock, monkeypatch):
    from crowdraise.dashboards import push

    pushed = set()
    monkeypatch.setattr(push, "invalidate", lambda users, sections: pushed.update(users))
    dist = funded(dcc, computed(dcc, clock, onboard=True), run=True)
    a = rows(dist)[0]
    [investment] = api(a.investor).get(f"{API}/dashboards/investor").json()["investments"]
    assert investment["returns_minor"] == 50_000
    assert investment["last_distribution"]["distribution_id"] == str(dist.pk)
    founder = api(dist.startup.owner).get(f"{API}/dashboards/founder").content.decode()
    assert f"/distributions/{dist.pk}" in founder
    assert {a.investor_id, dist.startup.owner_id} <= pushed


def test_dist_t63_investor_account(dcc, clock):
    dist = computed(dcc, clock, 1, onboard=True)
    [a] = rows(dist)
    account = PayoutAccount.objects.get(user=a.investor)
    assert api(a.investor).get(f"{API}/payouts/account").json()["status"] == "active"
    assert _state().get("connected_accounts", account.provider_account_id)["kind"] == "investor"
    with dcc(execute=True):
        fake_payments.simulate_account_updated(account.provider_account_id, external_account_id="ba_new")
    drain(dcc)
    funded(dcc, dist, run=True)
    a.refresh_from_db()
    assert (a.status, a.waiting_reason) == ("pending", "payout_account_change_hold")
    clock.move_to(dist.funded_at + timedelta(hours=73))
    run_daily(dcc)
    payout = Payout.objects.get(source="distribution")
    assert payout.status == "sent"
    entries = JournalEntry.objects.count()
    with dcc(execute=True):
        fake_payments.simulate_payout_paid(payout.provider_ref)
    drain(dcc)
    payout.refresh_from_db()
    assert payout.status == "paid" and payout.journal_entry is None and JournalEntry.objects.count() == entries
    [listed] = api(a.investor).get(f"{API}/payouts").json()["results"]
    assert listed["source"] == "distribution" and listed["distribution_id"] == str(dist.pk)


def test_dist_t64_founder_payout_unchanged(dcc):
    contract = entitled_contract(dcc, startup_of())
    onboarded(dcc, contract.founder)
    released(dcc, contract, 1)
    payout = Payout.objects.get()
    assert (payout.source, payout.source_id) == ("release", None)
    with dcc(execute=True):
        fake_payments.simulate_payout_paid(payout.provider_ref)
    drain(dcc)
    payout.refresh_from_db()
    assert payout.journal_entry.kind == "payout"
    assert ledger.balance(ledger.account("founder_payable", ("user", contract.founder_id))) == 0


def test_dist_suspended_investor_waits(dcc, clock):
    dist = computed(dcc, clock, 1, onboard=True)
    [a] = rows(dist)
    type(a.investor).objects.filter(pk=a.investor_id).update(status="suspended")
    funded(dcc, dist, run=True)
    a.refresh_from_db()
    assert (a.status, a.waiting_reason) == ("pending", "account_suspended")
    assert DistributionAllocation.objects.filter(status="sent").count() == 0
