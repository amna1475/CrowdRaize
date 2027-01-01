# mypy: ignore-errors
"""DIST-F04: consistency checks, investor challenges and payout holds (DIST-T29 … T40)."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from crowdraise.audit.models import AuditLog
from crowdraise.contracts.models import Contract
from crowdraise.disputes.models import Dispute
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold, PnLReport
from crowdraise.milestones import payouts
from crowdraise.milestones.models import Payout
from crowdraise.milestones.tests.support import active_contract, released
from crowdraise.platform.errors import DomainError

from .support import (
    API,
    NOW,
    Q1,
    Q2,
    admin,
    allocation,
    api,
    at,
    computed,
    document,
    drain,
    equity,
    investors_on,
    make_investor,
    notifications_for,
    post,
    quarter,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

REASON = "The reported revenue looks far too low to me."
DECIDE = "Checked the bank statements."


@pytest.fixture
def pair(dcc: Any) -> Any:
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        yield distribution, one, two


def flags() -> list[str]:
    return [f["code"] for f in PnLReport.objects.order_by("period_start").last().flags]


def statuses() -> list[str]:
    return list(DistributionAllocation.objects.order_by("contract__created_at").values_list("status", flat=True))


def challenge(dcc: Any, distribution: Any, row: Any, user: Any, reason: str = REASON):
    return post(dcc, user, f"/distributions/{distribution.pk}/allocations/{row.pk}/challenge", {"reason": reason})


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def hold_of(row: Any, source: str = "investor_challenge") -> PayoutHold:
    return PayoutHold.objects.get(target_id=row.pk, source=source)


def decide(dcc: Any, fn: Any, *args: Any, **kw: Any) -> Any:
    with dcc(execute=True):
        result = fn(*args, actor=admin(["payouts"]), **kw)
    drain(dcc)
    return result


@pytest.mark.parametrize(
    ("flag", "kw"),
    [
        ("net_mismatch", {"reported_net_minor": 5}),
        ("attachment_missing", {"net": 10_000_001}),
    ],
)
def test_dist_t29_a_flagged_report_holds_every_allocation(dcc: Any, flag: str, kw: dict) -> None:
    startup, contracts = investors_on(dcc, [equity("10.00"), equity("5.00")])
    quarter(dcc, startup, **kw)

    assert flags() == [flag]
    assert statuses() == ["held", "held"]
    assert PayoutHold.objects.filter(source="pnl_flag", status="active").count() == 2
    assert notifications_for(startup.owner, "payout.held").count() == 1
    for contract in contracts:
        assert notifications_for(contract.investor, "payout.held").count() == 1


def test_dist_t29_a_jump_of_more_than_half_without_notes(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, Q1, 1_000_000)
    quarter(dcc, startup, Q2, 1_510_000)

    assert flags() == ["large_change"]
    second = Distribution.objects.get(pnl_report__period_start=Q2[0])
    assert list(second.allocations.values_list("status", flat=True)) == ["held"]


@pytest.mark.parametrize(("net", "kw"), [(1_500_000, {}), (1_800_000, {"notes": "A large new customer."})])
def test_dist_t30_no_flag(dcc: Any, net: int, kw: dict) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, Q1, 1_000_000)
    assert flags() == []  # first period ever
    quarter(dcc, startup, Q2, net, **kw)
    assert flags() == []


def test_dist_t30_an_attachment_satisfies_the_large_revenue_rule(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, net=20_000_000, attachment_id=str(document(startup.owner).pk))
    assert flags() == []


def test_dist_t31_a_challenge_holds_only_that_investor(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    response = challenge(dcc, distribution, allocation(one), one.investor)

    assert response.status_code == 200, response.content
    assert (response.json()["status"], response.json()["hold_note"]) == ("held", "Under review")
    assert statuses() == ["held", "pending"]
    assert notifications_for(one.investor, "payout.held").count() == 1
    assert notifications_for(distribution.startup.owner, "payout.held").count() == 1
    assert not notifications_for(two.investor, "payout.held").exists()


def test_dist_t32_challenge_rules(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    mine = allocation(one)
    assert code(challenge(dcc, distribution, mine, two.investor)) == (404, "not_found")
    assert code(challenge(dcc, distribution, mine, distribution.startup.owner)) == (404, "not_found")
    assert code(challenge(dcc, distribution, mine, one.investor, "x" * 19)) == (400, "validation_error")
    assert challenge(dcc, distribution, mine, one.investor).status_code == 200
    assert code(challenge(dcc, distribution, mine, one.investor)) == (409, "already_challenged")

    DistributionAllocation.objects.filter(contract=two).update(status="sent")
    assert code(challenge(dcc, distribution, allocation(two), two.investor)) == (409, "allocation_not_challengeable")


def test_dist_t32_the_window_closes_after_14_days(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    with at(NOW + timedelta(days=15)):
        response = challenge(dcc, distribution, allocation(one), one.investor)
    assert code(response) == (409, "challenge_window_closed")


def test_dist_t33_payout_dispute(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    mine = allocation(one)

    def raise_(user: Any, row: Any):
        return post(dcc, user, "/disputes", {"subject_type": "payout", "subject_id": str(row.pk), "reason": REASON})

    assert code(raise_(two.investor, mine)) == (404, "not_found")
    assert code(raise_(distribution.startup.owner, mine)) == (404, "not_found")
    response = raise_(one.investor, mine)
    assert response.status_code == 201, response.content
    assert Contract.objects.get(pk=one.pk).status == "ACTIVE"
    assert statuses() == ["held", "pending"]
    assert hold_of(mine, "dispute").dispute_id == Dispute.objects.get().pk
    assert code(raise_(one.investor, mine)) == (409, "dispute_already_open")

    DistributionAllocation.objects.filter(contract=two).update(status="sent")
    assert code(raise_(two.investor, allocation(two))) == (409, "allocation_not_challengeable")


def test_dist_t34_two_holds_release_one_then_the_other(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    mine = allocation(one)
    challenge(dcc, distribution, mine, one.investor)
    with dcc(execute=True):
        payout_holds.create(scope="distribution_allocation", target_id=mine.pk, source="admin", reason="Checking.")

    decide(dcc, payout_holds.release, hold_of(mine), reason=DECIDE)
    assert statuses()[0] == "held"
    decide(dcc, payout_holds.release, hold_of(mine, "admin"), reason=DECIDE)
    assert statuses()[0] == "pending"


def test_dist_t35_correct_before_funding(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    mine = allocation(one)
    challenge(dcc, distribution, mine, one.investor)
    with dcc(execute=True):
        payout_holds.create(scope="distribution_allocation", target_id=mine.pk, source="admin", reason="Checking.")

    decide(dcc, payout_holds.correct, hold_of(mine), amount_minor=40_000, reason=DECIDE)

    distribution.refresh_from_db()
    assert (allocation(one).amount_minor, allocation(one).status) == (40_000, "pending")
    assert distribution.distributable_minor == 65_000
    assert not PayoutHold.objects.filter(status="active").exists()  # the Admin decided the final amount
    data = AuditLog.objects.get(action="payout_hold.corrected").data
    assert (data["before"], data["after"]) == ({"amount_minor": 50_000}, {"amount_minor": 40_000})
    assert data["reason"] == DECIDE


def test_dist_t36_correcting_to_zero_cancels(dcc: Any, pair: Any) -> None:
    distribution, one, two = pair
    for contract in (one, two):
        mine = allocation(contract)
        challenge(dcc, distribution, mine, contract.investor)
        decide(dcc, payout_holds.correct, hold_of(mine), amount_minor=0, reason=DECIDE)
        assert allocation(contract).status == "cancelled"
    distribution.refresh_from_db()
    assert (distribution.status, distribution.distributable_minor) == ("cancelled", 0)


def test_dist_t37_no_increase_after_funding(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    mine = allocation(one)
    challenge(dcc, distribution, mine, one.investor)
    Distribution.objects.filter(pk=distribution.pk).update(status="executing")
    with pytest.raises(DomainError) as raised:
        decide(dcc, payout_holds.correct, hold_of(mine), amount_minor=50_001, reason=DECIDE)
    assert raised.value.code == "correction_exceeds_funded"


def test_dist_t38_closed_holds_and_short_reasons(dcc: Any, pair: Any) -> None:
    distribution, one, _ = pair
    mine = allocation(one)
    challenge(dcc, distribution, mine, one.investor)
    hold = hold_of(mine)
    with pytest.raises(DomainError) as raised:
        decide(dcc, payout_holds.release, hold, reason="x" * 9)
    assert raised.value.code == "validation_error"
    decide(dcc, payout_holds.release, hold, reason=DECIDE)
    for fn, kw in ((payout_holds.release, {}), (payout_holds.correct, {"amount_minor": 1})):
        with pytest.raises(DomainError) as raised:
            decide(dcc, fn, hold, reason=DECIDE, **kw)
        assert raised.value.code == "hold_not_active"


@pytest.mark.parametrize("scope", ["user", "release_payout"])
def test_dist_t39_holds_block_milestone_payouts(dcc: Any, scope: str) -> None:
    contract = active_contract(dcc)
    if scope == "user":
        with dcc(execute=True):
            hold = payout_holds.create(scope=scope, target_id=contract.founder_id, source="admin", reason="Checking.")
        assert "payout_hold" in payouts.blockers(contract.founder, None)
        released(dcc, contract)
        payout = Payout.objects.get()
    else:
        with dcc(execute=True):
            other = payout_holds.create(scope="user", target_id=contract.founder_id, source="admin", reason="Wait.")
        released(dcc, contract)
        payout = Payout.objects.get()
        with dcc(execute=True):
            hold = payout_holds.create(scope=scope, target_id=payout.release_id, source="admin", reason="Checking.")
        decide(dcc, payout_holds.release, other, reason=DECIDE)
    assert (payout.status, payout.waiting_reason) == ("pending", "payout_hold")

    decide(dcc, payout_holds.release, hold, reason=DECIDE)
    with dcc(execute=True):
        assert payouts.send(payout.pk) is True


def test_dist_t40_investors_never_see_flags_or_figures(dcc: Any) -> None:
    startup, (one, _) = investors_on(dcc, [equity("10.00"), equity("5.00")])
    report_id = quarter(dcc, startup, net=30_000_000).json()["id"]
    distribution = Distribution.objects.get()
    client = api(one.investor)

    mine = client.get(f"{API}/distributions/{distribution.pk}").json()["allocations"][0]
    assert (mine["status"], mine["hold_note"]) == ("held", "Under review")
    seen = client.get(f"{API}/distributions/{distribution.pk}").content.decode()
    note = " ".join(str(n.body) + str(n.payload) for n in notifications_for(one.investor, "payout.held"))
    for text in (seen, note):
        assert "attachment_missing" not in text and "30000000" not in text
    assert "flags" not in client.get(f"{API}/pnl/{report_id}").json()
    assert api(make_investor()).get(f"{API}/distributions/{uuid4()}").status_code == 404
