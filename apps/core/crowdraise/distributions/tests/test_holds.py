# mypy: ignore-errors
"""DIST-T29 … DIST-T40: consistency checks, challenges and payout holds (F04)."""

from datetime import timedelta

import pytest

from crowdraise.audit.models import AuditLog
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold
from crowdraise.distributions.tests.support import (
    AFTER_Q1,
    AFTER_Q2,
    API,
    CHALLENGE,
    Q1,
    Q2,
    WHY,
    admin,
    api,
    challenge,
    code,
    computed,
    drain,
    entitled_contract,
    evidence_doc,
    fields,
    funded,
    hold_of,
    milestone,
    notifications_for,
    onboarded,
    post,
    released,
    report,
    rows,
    run_batch,
    startup_of,
)
from crowdraise.milestones import payouts
from crowdraise.milestones.models import Payout, Release
from crowdraise.platform.errors import DomainError

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _codes(row):
    return [flag["code"] for flag in row.flags]


def _decide(dcc, fn, *args, **kw):
    with dcc(execute=True):
        out = fn(*args, **kw)
    drain(dcc)
    return out


def test_dist_t29_flags_hold_everything(dcc, clock):
    startup = startup_of()
    contracts = [entitled_contract(dcc, startup) for _ in range(2)]
    clock.move_to(AFTER_Q1)
    first = report(dcc, startup, Q1, 11_000_000, 1_000_000, reported_net_minor=9)
    assert _codes(first) == ["net_mismatch", "attachment_missing"]
    dist = Distribution.objects.get()
    assert {r.status for r in rows(dist)} == {"held"}
    assert {h.source for h in PayoutHold.objects.all()} == {"pnl_flag"}
    assert notifications_for(startup.owner, "payout.held").count() == 1
    for contract in contracts:
        assert notifications_for(contract.investor, "payout.held").count() == 1
    clock.move_to(AFTER_Q2)
    doc = evidence_doc(startup.owner, kind="pnl_attachment")
    second = report(dcc, startup, Q2, 16_610_000, 1_510_000, attachment_id=str(doc.pk))
    assert _codes(second) == ["large_change"]


def test_dist_t30_no_flag(dcc, clock):
    startup = startup_of()
    entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q2)
    assert _codes(report(dcc, startup, Q1, 2_000_000, 1_000_000)) == []
    assert _codes(report(dcc, startup, Q2, 3_000_000, 1_500_000)) == []
    other = startup_of()
    clock.move_to("2027-02-15")
    entitled_contract(dcc, other)
    clock.move_to(AFTER_Q2)
    report(dcc, other, Q1, 2_000_000, 1_000_000)
    assert _codes(report(dcc, other, Q2, 3_600_000, 1_000_000, notes="We signed two large customers.")) == []


def test_dist_t31_challenge_holds_one(dcc, clock):
    a, b = rows(computed(dcc, clock))
    response = challenge(dcc, a)
    assert response.status_code == 200, response.content
    [own] = response.json()["allocations"]
    assert own["status"] == "held" and own["can_challenge"] is False
    assert own["holds"][0]["reason"] == CHALLENGE and own["holds"][0]["source"] == "investor_challenge"
    a.refresh_from_db()
    b.refresh_from_db()
    assert (a.status, b.status) == ("held", "pending")
    assert notifications_for(a.investor, "payout.held").count() == 1
    assert notifications_for(a.distribution.startup.owner, "payout.held").count() == 1
    assert not notifications_for(b.investor, "payout.held").exists()


def test_dist_t32_challenge_refused(dcc, clock):
    dist = computed(dcc, clock, 2)
    a, b = rows(dist)
    assert fields(challenge(dcc, a, "x" * 19)) == ["reason"]
    assert code(challenge(dcc, a, user=b.investor)) == (404, "not_found")
    assert code(challenge(dcc, a, user=dist.startup.owner)) == (404, "not_found")
    assert challenge(dcc, a).status_code == 200
    assert code(challenge(dcc, a)) == (409, "already_challenged")
    DistributionAllocation.objects.filter(pk=b.pk).update(status="sent")
    assert code(challenge(dcc, b)) == (409, "allocation_not_challengeable")
    DistributionAllocation.objects.filter(pk=b.pk).update(status="pending")
    clock.move_to(dist.created_at + timedelta(days=14, minutes=1))
    assert code(challenge(dcc, b)) == (409, "challenge_window_closed")


def _dispute(dcc, user, allocation):
    body = {"subject_type": "payout", "subject_id": str(allocation.pk), "reason": CHALLENGE}
    return post(dcc, user, "/disputes", body)


def test_dist_t33_formal_dispute(dcc, clock):
    dist = computed(dcc, clock)
    a, b = rows(dist)
    assert code(_dispute(dcc, b.investor, a)) == (404, "not_found")
    assert code(_dispute(dcc, dist.startup.owner, a)) == (404, "not_found")
    raised = _dispute(dcc, a.investor, a)
    assert raised.status_code == 201, raised.content
    a.refresh_from_db()
    a.contract.refresh_from_db()
    assert a.status == "held" and a.contract.status == "ACTIVE"
    hold = hold_of(a)
    assert hold.source == "dispute" and str(hold.dispute_id) == raised.json()["id"]
    assert code(_dispute(dcc, a.investor, a)) == (409, "dispute_already_open")
    DistributionAllocation.objects.filter(pk=b.pk).update(status="sent")
    assert code(_dispute(dcc, b.investor, b)) == (409, "allocation_not_challengeable")


def test_dist_t34_two_holds(dcc, clock):
    [a] = rows(computed(dcc, clock, 1))
    challenge(dcc, a)
    second = _decide(
        dcc, payout_holds.create, scope="distribution_allocation", target_id=a.pk, source="admin", reason=WHY
    )
    boss = admin(["payouts"])
    first = PayoutHold.objects.get(target_id=a.pk, source="investor_challenge")
    _decide(dcc, payout_holds.release, first, actor=boss, reason=WHY)
    a.refresh_from_db()
    assert a.status == "held"
    _decide(dcc, payout_holds.release, second, actor=boss, reason=WHY)
    a.refresh_from_db()
    assert a.status == "pending" and notifications_for(a.investor, "payout.released").count() == 1


def test_dist_t35_correct_before_payment(dcc, clock):
    dist = computed(dcc, clock)
    a, b = rows(dist)
    challenge(dcc, a)
    _decide(dcc, payout_holds.correct, hold_of(a), amount_minor=60_000, actor=admin(["payouts"]), reason=WHY)
    dist.refresh_from_db()
    a.refresh_from_db()
    assert (a.amount_minor, a.status, dist.distributable_minor, dist.status) == (60_000, "pending", 85_000, "computed")
    entry = AuditLog.objects.get(action="payout.corrected")
    text = str(entry.__dict__)
    assert "50000" in text and "60000" in text and WHY in text
    assert notifications_for(a.investor, "payout.corrected").count() == 1


def test_dist_t36_correct_to_zero(dcc, clock):
    dist = computed(dcc, clock)
    boss = admin(["payouts"])
    for row, left in zip(rows(dist), (25_000, 0), strict=True):
        challenge(dcc, row)
        _decide(dcc, payout_holds.correct, hold_of(row), amount_minor=0, actor=boss, reason=WHY)
        row.refresh_from_db()
        dist.refresh_from_db()
        assert row.status == "cancelled" and dist.distributable_minor == left
    assert dist.status == "cancelled"


def test_dist_t37_not_above_what_was_paid(dcc, clock):
    dist = computed(dcc, clock, 1)
    [a] = rows(dist)
    challenge(dcc, a)
    funded(dcc, dist)
    with pytest.raises(DomainError) as refused:
        payout_holds.correct(hold_of(a), amount_minor=50_001, actor=None, reason=WHY)
    assert (refused.value.status, refused.value.code) == (409, "correction_exceeds_funded")


def test_dist_t38_closed_hold_and_short_reason(dcc, clock):
    [a] = rows(computed(dcc, clock, 1))
    challenge(dcc, a)
    hold = hold_of(a)
    for call in (
        lambda reason: payout_holds.release(hold, actor=None, reason=reason),
        lambda reason: payout_holds.correct(hold, amount_minor=1, actor=None, reason=reason),
    ):
        with pytest.raises(DomainError) as short:
            call("x" * 9)
        assert short.value.code == "validation_error"
    _decide(dcc, payout_holds.release, hold, actor=None, reason=WHY)
    for call in (
        lambda: payout_holds.release(hold, actor=None, reason=WHY),
        lambda: payout_holds.correct(hold, amount_minor=1, actor=None, reason=WHY),
    ):
        with pytest.raises(DomainError) as closed:
            call()
        assert closed.value.code == "hold_not_active"


@pytest.mark.parametrize("scope", ["user", "release_payout"])
def test_dist_t39_holds_in_mile(dcc, clock, scope):
    contract = entitled_contract(dcc, startup_of())
    onboarded(dcc, contract.founder)
    if scope == "user":
        hold = _decide(
            dcc, payout_holds.create, scope="user", target_id=contract.founder_id, source="admin", reason=WHY
        )
        released(dcc, contract, 1)
    else:
        # The release exists before its payout is sent: hold the founder first, then swap to the release hold.
        first = _decide(
            dcc, payout_holds.create, scope="user", target_id=contract.founder_id, source="admin", reason=WHY
        )
        released(dcc, contract, 1)
        hold = _decide(
            dcc,
            payout_holds.create,
            scope="release_payout",
            target_id=Release.objects.get().pk,
            source="admin",
            reason=WHY,
        )
        _decide(dcc, payout_holds.release, first, actor=None, reason=WHY)
    payout = Payout.objects.get()
    assert payout.status == "pending" and payout.waiting_reason == "payout_hold"
    assert "payout_hold" in payouts.blockers(contract.founder, payout.release)
    _decide(dcc, payout_holds.release, hold, actor=None, reason=WHY)
    payout.refresh_from_db()
    assert payout.status == "sent" and milestone(contract).status == "released"


def test_dist_t40_investor_sees_no_flag(dcc, clock):
    dist = computed(dcc, clock, 1, reported_net_minor=5)
    [a] = rows(dist)
    body = api(a.investor).get(f"{API}/distributions/{dist.pk}")
    [own] = body.json()["allocations"]
    assert own["status"] == "held" and own["holds"][0]["source"] is None and own["holds"][0]["reason"] == ""
    assert "net_mismatch" not in body.content.decode()
    [note] = notifications_for(a.investor, "payout.held")
    assert "under review" in note.body and not any(ch.isdigit() for ch in note.body)
    founder = api(dist.startup.owner).get(f"{API}/distributions/{dist.pk}").json()
    assert founder["allocations"][0]["holds"][0]["source"] == "pnl_flag"


def test_dist_held_payment_is_not_sent(dcc, clock):
    dist = computed(dcc, clock, 1, onboard=True, reported_net_minor=5)
    funded(dcc, dist)
    assert run_batch(dcc, dist).status == "completed"
    assert rows(dist)[0].status == "held"
