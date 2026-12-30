# mypy: ignore-errors
"""DIST module pipeline checks P01 … P09 (docs/14-dist/architecture/dist.module.prompt.md §4): whole journeys across
F01 … F07. P10 (regression) is the whole backend suite, reported in the module report."""

from datetime import timedelta

import pytest
from django.utils import timezone

from crowdraise import ledger
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, LossEntry
from crowdraise.distributions.tests.support import (
    AFTER_Q1,
    AFTER_Q2,
    AFTER_Q3,
    API,
    Q1,
    Q2,
    Q3,
    WHY,
    admin,
    api,
    approve,
    assert_balanced,
    computed,
    drain,
    entitled_contract,
    equity,
    funded,
    hold_of,
    onboarded,
    pay_in,
    provider_calls,
    reconciled,
    released,
    report,
    revenue,
    rows,
    run_batch,
    run_daily,
    startup_of,
)
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest
from crowdraise.funding.tests.support import send_event
from crowdraise.ledger.models import JournalEntry
from crowdraise.milestones.models import Payout
from crowdraise.milestones.tests.support import raise_dispute
from crowdraise.payments.testing import fake_payments

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _clearing(dist):
    return ledger.balance(ledger.account("distribution_clearing", ("distribution", dist.pk)))


def _settle_banks(dcc):
    for payout in Payout.objects.filter(status="sent"):
        with dcc(execute=True):
            fake_payments.simulate_payout_paid(payout.provider_ref)
    drain(dcc)


def _reconcile_ok(dcc, clock):
    """P08: after every journey the provider's balances match the ledger."""
    clock.move_to(timezone.now() + timedelta(minutes=20))
    run = reconciled(dcc)
    assert (run.status, run.mismatches, run.skipped) == ("ok", [], 0)
    assert_balanced()


def _hold(dcc, fn, *args, **kw):
    with dcc(execute=True):
        fn(*args, **kw)
    drain(dcc)


def test_p01_revenue_share_from_contract_to_bank(dcc, clock):
    startup = startup_of()
    contract = entitled_contract(dcc, startup, revenue("2.00"))
    onboarded(dcc, contract.investor)
    clock.move_to(AFTER_Q1)
    dist = Distribution.objects.get(pnl_report=report(dcc, startup, Q1, 4_000_050, 5_000_000))
    funded(dcc, dist, run=True)
    _settle_banks(dcc)
    [row] = rows(dist)
    assert row.amount_minor == 80_001 and row.status == "sent" and dist.status == "completed"
    assert Payout.objects.get().status == "paid" and _clearing(dist) == 0
    statement = api(contract.investor).get(f"{API}/contracts/{contract.pk}/statement").json()
    assert statement["distributions_minor"] == 80_001
    _reconcile_ok(dcc, clock)


def test_p02_loss_then_two_profits(dcc, clock):
    startup = startup_of()
    for pct in ("7.00", "11.00", "13.00"):
        onboarded(dcc, entitled_contract(dcc, startup, equity(pct, "33.33")).investor)
    expected = []
    for when, period, rev, exp in (
        (AFTER_Q1, Q1, 0, 300_001),
        (AFTER_Q2, Q2, 1_000_003, 0),
        (AFTER_Q3, Q3, 700_007, 0),
    ):
        clock.move_to(when)
        made = report(dcc, startup, period, rev, exp, notes="Early quarters differ a lot.")
        dist = Distribution.objects.filter(pnl_report=made).first()
        if dist is None:
            continue
        funded(dcc, dist, run=True)
        assert dist.status == "completed" and _clearing(dist) == 0
        assert sum(r.amount_minor for r in rows(dist)) == dist.distributable_minor
        expected.append((dist.workings["profit_after_losses_minor"], dist.distributable_minor))
    # 31 % of 33.33 % of the profit left after the loss; the loss is used once
    assert expected == [(700_002, 72_326), (700_007, 72_327)]
    assert [(e.before_minor, e.after_minor) for e in LossEntry.objects.order_by("created_at")] == [
        (0, 300_001),
        (300_001, 0),
        (0, 0),
    ]
    _reconcile_ok(dcc, clock)


def test_p03_flagged_report(dcc, clock):
    dist = computed(dcc, clock, 3, onboard=True, reported_net_minor=7)
    a, b, last = rows(dist)
    assert {r.status for r in (a, b, last)} == {"held"}
    funded(dcc, dist, run=True)
    boss = admin(["payouts"])
    _hold(dcc, payout_holds.release, hold_of(a), actor=boss, reason=WHY)
    _hold(dcc, payout_holds.correct, hold_of(b), amount_minor=20_000, actor=boss, reason=WHY)
    dist.refresh_from_db()
    assert [(r.amount_minor, r.status) for r in rows(dist)] == [(50_000, "sent"), (25_000, "held"), (20_000, "sent")]
    [refund] = dist.refunds.all()
    assert (refund.amount_minor, refund.status, dist.status) == (5_000, "succeeded", "completed")
    assert _clearing(dist) == 25_000
    _reconcile_ok(dcc, clock)


def test_p04_failures(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, 3, onboard=True))
    fake_payments.fail_next("transfer_from_platform", times=4)  # every row fails once, one row twice
    run_batch(dcc, dist)
    assert dist.status == "partially_failed"
    request = MoneyRetryRequest.objects.get()
    _hold(dcc, retries.confirm, request, actor=admin(["payouts"]), reason=WHY)
    dist.refresh_from_db()
    assert dist.status == "completed" and {r.status for r in rows(dist)} == {"sent"}
    assert JournalEntry.objects.filter(kind="transfer_out", ref_type="distribution_allocation").count() == 3
    assert _clearing(dist) == 0
    _reconcile_ok(dcc, clock)


def test_p05_duplicates(dcc, clock):
    dist = computed(dcc, clock, onboard=True)
    approve(dcc, dist)
    assert approve(dcc, dist).status_code == 409
    pay_in(dcc, dist)
    for n in range(3):
        event = {
            "payment_request_id": dist.funding_provider_ref,
            "charge_id": dist.funding_charge_id,
            "amount_minor": dist.total_due_minor,
            "currency": "USD",
            "method": "ach_debit",
            "metadata": {"kind": "distribution", "distribution_id": str(dist.pk), "attempt": "1"},
        }
        assert send_event(dcc, "payment_request.succeeded", event, event_id=f"evt_again_{n % 2}").status_code == 200
    for _ in range(3):
        run_batch(dcc, dist)
        run_daily(dcc)
    assert JournalEntry.objects.filter(kind="distribution_in").count() == 3
    assert JournalEntry.objects.filter(kind="transfer_out").count() == 2
    assert len(provider_calls("transfer_from_platform")) == 2
    _reconcile_ok(dcc, clock)


def test_p06_contract_disputed_before_sending(dcc, clock):
    dist = funded(dcc, computed(dcc, clock, onboard=True))
    a, b = rows(dist)
    raise_dispute(dcc, "contract", a.contract, a.investor)
    run_batch(dcc, dist)
    a.contract.refresh_from_db()
    assert a.contract.status == "DISPUTED"
    assert [r.status for r in rows(dist)] == ["sent", "sent"] and dist.status == "completed"
    _reconcile_ok(dcc, clock)


def test_p07_other_retry_kinds_still_work(dcc, clock):
    dist = computed(dcc, clock, 1, onboard=True)
    contract = rows(dist)[0].contract
    onboarded(dcc, contract.founder)
    fake_payments.fail_next("transfer_to_connected_account", times=2)
    released(dcc, contract, 1)
    funded(dcc, dist)
    fake_payments.fail_next("transfer_from_platform", times=2)
    run_batch(dcc, dist)
    waiting = MoneyRetryRequest.objects.filter(status="awaiting_confirmation")
    assert {r.ref_type for r in waiting} == {"release_transfer", "distribution_allocation"}
    boss = admin(["payouts"])
    for request in waiting:
        _hold(dcc, retries.confirm, request, actor=boss, reason=WHY)
    dist.refresh_from_db()
    assert dist.status == "completed"
    assert set(Payout.objects.values_list("source", "status")) == {("release", "sent"), ("distribution", "sent")}
    _reconcile_ok(dcc, clock)
