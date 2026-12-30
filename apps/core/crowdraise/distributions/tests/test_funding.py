# mypy: ignore-errors
"""DIST-T41 … DIST-T50: approval, the founder's payment and refunds of corrections (F05)."""

import uuid
from datetime import timedelta

import pytest

from crowdraise import ledger
from crowdraise.distributions import batch, payout_holds
from crowdraise.distributions.models import Distribution, DistributionRefund
from crowdraise.distributions.tests.support import (
    API,
    WHY,
    admin,
    api,
    approve,
    assert_balanced,
    challenge,
    code,
    computed,
    drain,
    funded,
    hold_of,
    notifications_for,
    pay_in,
    post,
    provider_calls,
    rows,
    run_batch,
    run_daily,
)
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest, UnmatchedPayment
from crowdraise.funding.tests.support import send_event
from crowdraise.ledger.models import JournalEntry
from crowdraise.payments.testing import fake_payments

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _clearing(dist):
    return ledger.balance(ledger.account("distribution_clearing", ("distribution", dist.pk)))


def _statement(contract):
    return api(contract.investor).get(f"{API}/contracts/{contract.pk}/statement").json()


def _correct(dcc, row, amount):
    with dcc(execute=True):
        payout_holds.correct(hold_of(row), amount_minor=amount, actor=admin(["payouts"]), reason=WHY)
    drain(dcc)


def _success(dist, **changes):
    data = {
        "payment_request_id": dist.funding_provider_ref,
        "charge_id": f"chg_{uuid.uuid4().hex[:8]}",
        "amount_minor": dist.total_due_minor,
        "currency": "USD",
        "method": "ach_debit",
        "metadata": {"kind": "distribution", "distribution_id": str(dist.pk), "attempt": str(dist.attempt)},
        "failure_code": None,
        "return_code": None,
        "fee_minor": 0,
    }
    return {**data, **changes}


def test_dist_t41_approve_and_pay(dcc, clock):
    dist = computed(dcc, clock)
    body = approve(dcc, dist).json()
    assert body["status"] == "funding" and body["payment"]["url"].startswith("http")
    assert body["payment"]["total_due_minor"] == 75_000 + body["payment"]["processing_cost_minor"] > 75_000
    dist = pay_in(dcc, dist, run=False)
    assert dist.status == "executing"
    entries = JournalEntry.objects.filter(kind="distribution_in", ref_type="distribution_allocation")
    assert {e.contract_id for e in entries} == {r.contract_id for r in rows(dist)} and entries.count() == 2
    cost = JournalEntry.objects.get(kind="distribution_in", ref_type="distribution")
    assert max(p.amount_minor for p in cost.postings.all()) == dist.processing_cost_minor
    assert _clearing(dist) == 75_000
    assert _statement(rows(dist)[0].contract)["distributions_minor"] == 50_000
    assert_balanced()


def test_dist_t42_approve_refused(dcc, clock, stranger, monkeypatch):
    dist = computed(dcc, clock)
    assert code(approve(dcc, dist, rows(dist)[0].investor)) == (403, "forbidden_role")
    assert code(approve(dcc, dist, stranger)) == (404, "not_found")
    monkeypatch.setattr("crowdraise.funding.gate.enabled", lambda: False)
    assert code(approve(dcc, dist)) == (409, "held_payments_disabled")
    monkeypatch.undo()
    key = str(uuid.uuid4())
    first = approve(dcc, dist, key=key)
    assert approve(dcc, dist, key=key).json() == first.json()
    assert code(approve(dcc, dist)) == (409, "invalid_status_transition")
    Distribution.objects.filter(pk=dist.pk).update(status="cancelled")
    assert code(approve(dcc, dist)) == (409, "invalid_status_transition")


def test_dist_t43_replayed_webhook(dcc, clock):
    dist = computed(dcc, clock)
    approve(dcc, dist)
    dist.refresh_from_db()
    data = _success(dist)
    for i in range(5):
        assert send_event(dcc, "payment_request.succeeded", data, event_id=f"evt_same_{i % 2}").status_code == 200
    assert JournalEntry.objects.filter(kind="distribution_in").count() == 3
    assert not UnmatchedPayment.objects.exists()


def test_dist_t44_unmatched_money(dcc, clock):
    dist = computed(dcc, clock)
    approve(dcc, dist)
    dist.refresh_from_db()
    meta = {"kind": "distribution", "distribution_id": str(uuid.uuid4())}
    for changes, reason in (
        ({"amount_minor": 5}, "amount_mismatch"),
        ({"payment_request_id": "pr_old"}, "superseded_request"),
        ({"metadata": meta}, "unknown_reference"),
    ):
        send_event(dcc, "payment_request.succeeded", _success(dist, **changes))
        assert UnmatchedPayment.objects.filter(reason=reason).count() == 1
        dist.refresh_from_db()
        assert dist.status == "funding"
    assert UnmatchedPayment.objects.count() == 3 and not JournalEntry.objects.filter(kind="distribution_in").exists()


def test_dist_t45_failed_then_paid(dcc, clock):
    dist = computed(dcc, clock)
    approve(dcc, dist)
    dist.refresh_from_db()
    old = dist.funding_provider_ref
    with dcc(execute=True):
        fake_payments.simulate_processing(old)
    assert code(post(dcc, dist.startup.owner, f"/distributions/{dist.pk}/funding-link")) == (409, "payment_processing")
    with dcc(execute=True):
        fake_payments.simulate_failure(old)
    drain(dcc)
    assert notifications_for(dist.startup.owner, "payment.failed").count() == 1
    link = post(dcc, dist.startup.owner, f"/distributions/{dist.pk}/funding-link")
    assert link.status_code == 200, link.content
    dist.refresh_from_db()
    assert dist.attempt == 2 and dist.funding_provider_ref != old
    again = post(dcc, dist.startup.owner, f"/distributions/{dist.pk}/funding-link").json()
    assert again["payment"]["url"] == link.json()["payment"]["url"]
    assert pay_in(dcc, dist, run=False).status == "executing"


def test_dist_t46_provider_down(dcc, clock):
    dist = computed(dcc, clock)
    fake_payments.fail_next("create_payment_request", times=2)
    response = approve(dcc, dist)
    assert response.status_code == 200 and response.json()["status"] == "approved"
    link = f"/distributions/{dist.pk}/funding-link"
    assert code(post(dcc, dist.startup.owner, link)) == (503, "provider_unavailable")
    assert post(dcc, dist.startup.owner, link).json()["status"] == "funding"


def test_dist_t47_correction_before_payment(dcc, clock):
    dist = computed(dcc, clock)
    approve(dcc, dist)
    dist.refresh_from_db()
    old = dist.funding_provider_ref
    a = rows(dist)[0]
    challenge(dcc, a)
    _correct(dcc, a, 40_000)
    dist.refresh_from_db()
    assert (dist.status, dist.distributable_minor, dist.funding_provider_ref) == ("computed", 65_000, "")
    with dcc(execute=True):
        fake_payments.simulate_success(old)
    drain(dcc)
    dist.refresh_from_db()
    assert dist.status == "computed" and UnmatchedPayment.objects.get().reason == "superseded_request"
    assert funded(dcc, dist).status == "executing" and _clearing(dist) == 65_000


def test_dist_t48_correction_after_payment(dcc, clock):
    dist = computed(dcc, clock, onboard=True)
    a, b = rows(dist)
    challenge(dcc, a)
    funded(dcc, dist)
    fake_payments.fail_next("refund", times=2)
    _correct(dcc, a, 30_000)
    refund = DistributionRefund.objects.get()
    assert (refund.status, refund.amount_minor) == ("failed", 20_000)
    request = MoneyRetryRequest.objects.get(kind="refund")
    with dcc(execute=True):
        retries.confirm(request, actor=admin(["payouts"]), reason=WHY)
    drain(dcc)
    refund.refresh_from_db()
    dist.refresh_from_db()
    assert refund.status == "succeeded" and dist.status == "completed" and _clearing(dist) == 0
    assert _statement(a.contract)["distributions_minor"] == 30_000
    assert notifications_for(dist.startup.owner, "refund.completed").count() == 1
    assert JournalEntry.objects.filter(kind="refund").count() == 1
    boss = admin(["payouts"])
    for status in ("succeeded", "failed"):
        send_event(dcc, f"refund.{status}", {"id": refund.provider_ref, "status": status})
    refund.refresh_from_db()
    assert refund.status == "succeeded" and JournalEntry.objects.filter(kind="refund").count() == 1
    assert notifications_for(boss, "transfer.failed").count() == 1
    assert_balanced()


def test_dist_t48_refund_webhook_for_a_pending_row(dcc, clock):
    dist = computed(dcc, clock, 1)
    [a] = rows(dist)
    challenge(dcc, a)
    funded(dcc, dist)
    fake_payments.fail_next("refund", times=2)
    _correct(dcc, a, 30_000)
    DistributionRefund.objects.update(status="pending", provider_ref="re_later")
    send_event(dcc, "refund.succeeded", {"id": "re_later", "status": "succeeded"})
    assert DistributionRefund.objects.get().status == "succeeded" and _clearing(dist) == 30_000
    assert not MoneyRetryRequest.objects.filter(status="awaiting_confirmation").exists()


def test_dist_t49_return_before_any_transfer(dcc, clock):
    dist = computed(dcc, clock)  # nobody has a payout account, so nothing can leave
    funded(dcc, dist, run=True)
    assert dist.status == "executing"
    with dcc(execute=True):
        fake_payments.simulate_ach_return(dist.funding_provider_ref)
    drain(dcc)
    dist.refresh_from_db()
    assert (dist.status, dist.attempt, _clearing(dist)) == ("funding", 2, 0)
    assert notifications_for(dist.startup.owner, "payment.returned").count() == 1
    assert _statement(rows(dist)[0].contract)["distributions_minor"] == 0
    assert post(dcc, dist.startup.owner, f"/distributions/{dist.pk}/funding-link").status_code == 200
    pay_in(dcc, dist)
    assert _clearing(dist) == 75_000 and _statement(rows(dist)[0].contract)["distributions_minor"] == 50_000


def test_dist_t49_return_after_a_transfer(dcc, clock):
    from crowdraise.distributions.tests.support import onboarded

    boss = admin(["payouts"])
    dist = computed(dcc, clock)
    a, b = rows(dist)
    onboarded(dcc, a.investor)
    funded(dcc, dist, run=True)
    entries = JournalEntry.objects.count()
    with dcc(execute=True):
        fake_payments.simulate_ach_return(dist.funding_provider_ref)
    drain(dcc)
    b.refresh_from_db()
    a.refresh_from_db()
    assert (a.status, b.status, hold_of(b).source) == ("sent", "held", "admin")
    assert JournalEntry.objects.count() == entries
    assert notifications_for(boss, "transfer.failed").count() == 1


def test_dist_t50_unpaid_reminders(dcc, clock):
    boss = admin(["payouts"])
    dist = computed(dcc, clock)
    approve(dcc, dist)
    dist.refresh_from_db()
    founder = dist.startup.owner
    for days, founder_count, admin_count in ((13, 0, 0), (14, 1, 0), (20, 1, 0), (30, 1, 1), (31, 1, 1)):
        clock.move_to(dist.approved_at + timedelta(days=days, minutes=1))
        run_daily(dcc)
        assert notifications_for(founder, "distribution.funding_reminder").count() == founder_count
        assert notifications_for(boss, "distribution.funding_reminder").count() == admin_count


def test_dist_t50_each_executor_gets_its_own_refs():
    from crowdraise.distributions import refunds
    from crowdraise.funding import refunds as fund_refunds
    from crowdraise.funding import treasury

    assert retries.executor_for("refund", "distribution_refund") is refunds.retry_executor
    assert retries.executor_for("refund", "refund") is fund_refunds.retry_refund
    assert retries.executor_for("transfer", "distribution_allocation") is batch.retry_executor
    assert retries.executor_for("transfer", "treasury_move") is treasury.retry_executor


def test_dist_payment_key_and_cost(dcc, clock):
    dist = computed(dcc, clock)
    approve(dcc, dist)
    [call] = [c for c in provider_calls("create_payment_request") if c["metadata"]["kind"] == "distribution"]
    assert call["idempotency_key"] == f"dist-fund:{dist.pk}:1" and call["method"] == "ach_debit"
    assert run_batch(dcc, dist).status == "funding"  # not paid: the batch does nothing
