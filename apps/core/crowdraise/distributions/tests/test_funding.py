# mypy: ignore-errors
"""DIST-F05: approval, founder funding, after-funding corrections and reminders (DIST-T41 … T50)."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from crowdraise.contracts.models import Contract
from crowdraise.distributions import funding, payout_holds
from crowdraise.distributions.models import Distribution, DistributionAllocation, DistributionRefund, PayoutHold
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest, UnmatchedPayment
from crowdraise.funding.tests.support import send_event
from crowdraise.ledger import services as ledger
from crowdraise.ledger.models import JournalEntry
from crowdraise.milestones import statements
from crowdraise.payments.testing import fake_payments

from .support import (
    NOW,
    admin,
    allocation,
    approve,
    at,
    computed,
    drain,
    funded,
    notifications_for,
    post,
    refreshed,
    settle,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

DECIDE = "Checked the bank statements."


@pytest.fixture
def pair(dcc: Any) -> Any:
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        yield distribution, one, two


def clearing(distribution: Any) -> int:
    return ledger.balance(ledger.account("distribution_clearing", ("distribution", distribution.pk), "USD"))


def entries(kind: str = "distribution_in") -> int:
    return JournalEntry.objects.filter(kind=kind).count()


def shown(contract: Contract) -> int:
    return statements.totals(Contract.objects.get(pk=contract.pk))["distributions_minor"]


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def request_of(distribution: Any) -> dict:
    return fake_payments.payment_request(refreshed(distribution).funding_provider_ref)


def event_data(distribution: Any, **changes: Any) -> dict:
    doc = request_of(distribution)
    data = {
        "payment_request_id": doc["id"],
        "charge_id": f"chg_{uuid4().hex[:8]}",
        "amount_minor": doc["amount_minor"],
        "currency": "USD",
        "metadata": doc["metadata"],
        "failure_code": None,
        "return_code": None,
        "fee_minor": 0,
    }
    data.update(changes)
    return data


def hold_and_correct(dcc: Any, contract: Contract, amount: int) -> None:
    row = allocation(contract)
    with dcc(execute=True):
        hold = payout_holds.create(scope="distribution_allocation", target_id=row.pk, source="admin", reason="Check.")
        payout_holds.correct(hold, amount_minor=amount, actor=admin(["payouts"]), reason=DECIDE)
    drain(dcc)


def test_dist_t41_approve_then_pay(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    response = approve(dcc, distribution)

    data = response.json()
    assert response.status_code == 200, response.content
    assert (data["status"], data["funding_link_url"] != "") == ("funding", True)
    cost = data["processing_cost_minor"]
    assert cost > 0 and request_of(distribution)["amount_minor"] == 75_000 + cost

    settle(dcc, refreshed(distribution).funding_provider_ref)
    assert refreshed(distribution).status == "executing"
    per_allocation = JournalEntry.objects.filter(kind="distribution_in", ref_type="distribution_allocation")
    assert sorted(per_allocation.values_list("contract_id", flat=True)) == sorted([one.pk, two.pk])
    assert entries() == 3  # one per allocation plus the processing cost
    assert clearing(distribution) == 75_000
    assert (shown(one), shown(two)) == (50_000, 25_000)


def test_dist_t41_processing_cost_covers_itself(dcc: Any) -> None:
    """The fake charges its fee on everything paid, so the cost added on top must cover its own fee too."""
    distribution, _ = computed(dcc, "10.00", net=2_000_000)
    cost = funding.processing_cost(100_000)
    from crowdraise.payments.fake import processing_cost as charged

    assert charged(100_000 + cost, "ach_debit") <= cost
    assert distribution.distributable_minor == 100_000


def test_dist_t42_approval_rules(dcc: Any, pair: Any, settings: Any) -> None:
    distribution, one, _ = pair
    assert code(approve(dcc, distribution, one.investor)) == (404, "not_found")
    first = approve(dcc, distribution, key="approve-1")
    assert approve(dcc, distribution, key="approve-1").json() == first.json()
    assert code(approve(dcc, distribution)) == (409, "invalid_status_transition")
    Distribution.objects.filter(pk=distribution.pk).update(status="cancelled")
    assert code(approve(dcc, distribution)) == (409, "invalid_status_transition")


def test_dist_t42_funding_gate(dcc: Any, pair: Any, monkeypatch: Any) -> None:
    from crowdraise.funding import gate
    from crowdraise.platform.errors import DomainError

    def closed() -> None:
        raise DomainError("held_payments_disabled", "Payments are switched off.", 409)

    monkeypatch.setattr(gate, "assert_enabled", closed)
    assert code(approve(dcc, pair[0])) == (409, "held_payments_disabled")
    assert refreshed(pair[0]).status == "computed"


def test_dist_t43_success_replayed_posts_once(dcc: Any, pair: Any) -> None:
    distribution = pair[0]
    approve(dcc, distribution)
    data = event_data(distribution)
    for _ in range(5):
        assert send_event(dcc, "payment_request.succeeded", data, event_id="evt_same").status_code == 200
    send_event(dcc, "payment_request.succeeded", data)  # same charge, new event

    assert entries() == 3
    assert clearing(distribution) == 75_000
    assert not UnmatchedPayment.objects.exists()


@pytest.mark.parametrize(
    "changes",
    [
        {"amount_minor": 75_000},
        {"payment_request_id": "pr_superseded"},
        {"metadata": {"kind": "distribution", "distribution_id": str(uuid4())}},
    ],
    ids=["amount", "superseded", "unknown"],
)
def test_dist_t44_money_that_does_not_match_is_parked(dcc: Any, pair: Any, changes: dict) -> None:
    distribution = pair[0]
    approve(dcc, distribution)
    send_event(dcc, "payment_request.succeeded", event_data(distribution, **changes))

    assert UnmatchedPayment.objects.count() == 1
    assert refreshed(distribution).status == "funding"
    assert entries() == 0


def test_dist_t45_failed_debit_then_a_new_link(dcc: Any, pair: Any) -> None:
    distribution = pair[0]
    approve(dcc, distribution)
    first = refreshed(distribution).funding_provider_ref
    settle(dcc, first, "simulate_failure")
    assert refreshed(distribution).status == "funding"
    assert notifications_for(distribution.startup.owner, "payment.failed").count() == 1

    response = post(dcc, distribution.startup.owner, f"/distributions/{distribution.pk}/funding-link")
    assert response.status_code == 200
    second = refreshed(distribution).funding_provider_ref
    assert second != first
    settle(dcc, second)
    assert refreshed(distribution).status == "executing"


def test_dist_t46_provider_down_at_approval(dcc: Any, pair: Any) -> None:
    distribution = pair[0]
    fake_payments.fail_next("create_payment_request")
    response = approve(dcc, distribution)

    assert (response.status_code, response.json()["status"]) == (200, "approved")
    link = post(dcc, distribution.startup.owner, f"/distributions/{distribution.pk}/funding-link")
    assert link.json()["status"] == "funding" and link.json()["funding_link_url"]


def test_dist_t47_correction_between_approval_and_payment(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    approve(dcc, distribution)
    old = event_data(distribution)
    hold_and_correct(dcc, one, 40_000)

    refreshed(distribution)
    assert (distribution.status, distribution.distributable_minor) == ("computed", 65_000)
    assert distribution.funding_link_url == ""
    send_event(dcc, "payment_request.succeeded", old)
    assert entries() == 0 and UnmatchedPayment.objects.count() == 1
    assert approve(dcc, distribution).status_code == 200
    assert request_of(distribution)["amount_minor"] == 65_000 + refreshed(distribution).processing_cost_minor


def test_dist_t47_correction_waits_for_a_payment_in_flight(dcc: Any, pair: Any) -> None:
    from crowdraise.platform.errors import DomainError

    distribution, one, _ = pair
    approve(dcc, distribution)
    settle(dcc, refreshed(distribution).funding_provider_ref, "simulate_processing")
    with pytest.raises(DomainError) as raised:
        hold_and_correct(dcc, one, 40_000)
    assert raised.value.code == "payment_processing"


def test_dist_t48_correction_after_payment_refunds_once(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    funded(dcc, distribution)
    hold_and_correct(dcc, one, 40_000)

    refund = DistributionRefund.objects.get()
    assert (refund.status, refund.amount_minor) == ("succeeded", 10_000)
    assert shown(one) == 40_000
    assert clearing(distribution) == 65_000
    with dcc(execute=True):
        funding.execute_refund(refund.pk)
    assert entries("refund") == 1


def test_dist_t48_refund_failing_twice_waits_for_an_admin(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    funded(dcc, distribution)
    fake_payments.fail_next("refund", times=2)
    hold_and_correct(dcc, one, 40_000)

    refund = DistributionRefund.objects.get()
    request = MoneyRetryRequest.objects.get()
    assert (refund.status, request.ref_type, shown(one)) == ("failed", "distribution_refund", 50_000)
    with dcc(execute=True):
        retries.confirm(request, actor=admin(["monitoring"]), reason=DECIDE)
    drain(dcc)
    assert refreshed(refund).status == "succeeded" and shown(one) == 40_000 and entries("refund") == 1


def test_dist_t48_refund_webhooks(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    funded(dcc, distribution)
    fake_payments.fail_next("refund", times=2)
    hold_and_correct(dcc, one, 40_000)
    DistributionRefund.objects.update(status="pending", provider_ref="re_later")

    data = {"refund_id": "re_later", "status": "succeeded"}
    for _ in range(2):
        send_event(dcc, "refund.succeeded", data)
    assert DistributionRefund.objects.get().status == "succeeded" and entries("refund") == 1

    send_event(dcc, "refund.failed", {"refund_id": "re_later", "status": "failed"})
    assert DistributionRefund.objects.get().status == "succeeded" and entries("refund") == 1


def test_dist_t49_ach_return_before_any_transfer(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    funded(dcc, distribution)
    settle(dcc, distribution.funding_provider_ref, "simulate_ach_return")

    assert (refreshed(distribution).status, clearing(distribution), shown(one)) == ("funding", 0, 0)
    post(dcc, distribution.startup.owner, f"/distributions/{distribution.pk}/funding-link")
    settle(dcc, refreshed(distribution).funding_provider_ref)
    assert (refreshed(distribution).status, clearing(distribution), shown(one)) == ("executing", 75_000, 50_000)


def test_dist_t49_ach_return_after_a_transfer(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    funded(dcc, distribution)
    DistributionAllocation.objects.filter(contract=one).update(status="sent")
    reviewer = admin(["payouts"])
    before = JournalEntry.objects.count()
    settle(dcc, distribution.funding_provider_ref, "simulate_ach_return")

    assert JournalEntry.objects.count() == before
    assert refreshed(distribution).status == "executing"
    held = PayoutHold.objects.filter(source="admin", status="active")
    assert allocation(two).pk in set(held.values_list("target_id", flat=True))
    assert notifications_for(reviewer, "payment.returned").count() == 1


def test_dist_t50_funding_reminders(dcc: Any, pair: Any) -> None:
    distribution = pair[0]
    reviewer = admin(["payouts"])
    approve(dcc, distribution)

    def sweep(days: int) -> tuple[int, int]:
        with dcc(execute=True):
            funding.process_reminders(refreshed(distribution).approved_at + timedelta(days=days))
        drain(dcc)
        owner = notifications_for(distribution.startup.owner, "distribution.funding_reminder").count()
        return owner, notifications_for(reviewer, "distribution.funding_reminder").count()

    assert [sweep(d) for d in (13, 14, 14, 29, 30, 45)] == [(0, 0), (1, 0), (1, 0), (1, 0), (1, 1), (1, 1)]


def test_dist_t50_refund_executors_are_dispatched_by_ref_type() -> None:
    from crowdraise.distributions import funding as dist_funding
    from crowdraise.funding import refunds

    assert retries.executor_for("refund", "refund") is refunds.retry_refund
    assert retries.executor_for("refund") is refunds.retry_refund
    assert retries.executor_for("refund", "distribution_refund") is dist_funding.retry_refund


def test_dist_t41_openapi_names_the_operations() -> None:
    schema = api_schema()
    assert {"distribution_approve", "distribution_funding_link"} <= schema


def api_schema() -> set[str]:
    from drf_spectacular.generators import SchemaGenerator

    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    return {op["operationId"] for item in paths.values() for op in item.values()}
