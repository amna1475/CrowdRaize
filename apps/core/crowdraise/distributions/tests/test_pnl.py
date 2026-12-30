# mypy: ignore-errors
"""DIST-T01 … DIST-T10: P&L reports and reminders (F01)."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from crowdraise.audit.models import AuditLog
from crowdraise.contracts.models import Contract
from crowdraise.distributions import periods, reminders
from crowdraise.distributions.models import Distribution, PnLReport
from crowdraise.distributions.tests.support import (
    AFTER_Q1,
    API,
    Q1,
    WHY,
    admin,
    api,
    code,
    drain,
    entitled_contract,
    equity,
    evidence_doc,
    fields,
    notifications_for,
    pnl_body,
    post,
    report,
    send_report,
    startup_of,
)
from crowdraise.events.models import OutboxEvent
from crowdraise.notifications.models import Notification

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]
MARCH = (date(2027, 3, 1), date(2027, 3, 31))


def _one(dcc, clock, extra=None):
    startup = startup_of()
    contract = entitled_contract(dcc, startup, extra)
    clock.move_to(AFTER_Q1)
    return startup, contract


def test_dist_t01_submit_whole_quarter(dcc, clock):
    startup, contract = _one(dcc, clock)
    response = send_report(dcc, startup, Q1, 5_000_000, 4_000_000)
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["status"] == "accepted" and body["frequency"] == "quarterly"
    assert body["net_profit_minor"] == 1_000_000
    assert OutboxEvent.objects.filter(type="pnl.accepted").count() == 1
    assert OutboxEvent.objects.filter(type="pnl.submitted").count() == 1
    assert notifications_for(contract.investor, "pnl.submitted").count() == 1


def test_dist_t02_repeats(dcc, clock):
    startup, _ = _one(dcc, clock)
    key = str(uuid.uuid4())
    first = send_report(dcc, startup, Q1, 5_000_000, 4_000_000, key=key)
    again = send_report(dcc, startup, Q1, 5_000_000, 4_000_000, key=key)
    assert (again.status_code, again.json()) == (201, first.json())
    assert code(send_report(dcc, startup, Q1, 1, 1)) == (409, "pnl_period_exists")
    assert PnLReport.objects.count() == 1


def test_dist_t03_wrong_periods(dcc, clock):
    startup, _ = _one(dcc, clock)
    odd = (date(2027, 1, 1), date(2027, 2, 14))
    assert fields(send_report(dcc, startup, odd, 1, 1)) == ["period_end"]
    running = (date(2027, 4, 1), date(2027, 6, 30))
    assert fields(send_report(dcc, startup, running, 1, 1)) == ["period_end"]
    assert code(send_report(dcc, startup, MARCH, 1, 1)) == (409, "no_distribution_contract")


@pytest.mark.parametrize(
    "extra",
    [
        {"instrument": "safe", "valuation_cap": 500_000_000, "distribution_frequency": "quarterly"},
        {"instrument": "convertible_note", "discount_pct": "20.00", "distribution_frequency": "quarterly"},
        equity(ratio=None, frequency=None),
        equity(ratio=None),
    ],
)
def test_dist_t04_no_entitlement(dcc, clock, extra):
    startup, _ = _one(dcc, clock, extra)
    assert code(send_report(dcc, startup, Q1, 1, 1)) == (409, "no_distribution_contract")


def test_dist_t05_two_series(dcc, clock):
    startup, _ = _one(dcc, clock)
    clock.move_to(datetime(2027, 2, 11, tzinfo=UTC))
    entitled_contract(dcc, startup, equity("5.00", frequency="monthly"))
    clock.move_to(AFTER_Q1)
    monthly = report(dcc, startup, MARCH, 3_000_000, 2_000_000)
    quarterly = report(dcc, startup, Q1, 5_000_000, 4_000_000)
    assert (monthly.frequency, quarterly.frequency) == ("monthly", "quarterly")
    assert Distribution.objects.get(pnl_report=monthly).allocations.count() == 1
    assert Distribution.objects.get(pnl_report=quarterly).allocations.count() == 1


def test_dist_t06_bad_input(dcc, clock, stranger):
    startup, _ = _one(dcc, clock)
    assert fields(send_report(dcc, startup, Q1, 1, 1, currency="EUR")) == ["currency"]
    assert fields(send_report(dcc, startup, Q1, -1, 1)) == ["revenue_minor"]
    assert fields(send_report(dcc, startup, Q1, 10.5, 2.0)) == ["expenses_minor", "revenue_minor"]
    assert fields(send_report(dcc, startup, Q1, "100", True)) == ["expenses_minor", "revenue_minor"]
    assert fields(send_report(dcc, startup, Q1, 1, 1, notes="n" * 2001)) == ["notes"]
    owner = startup.owner
    for bad in (
        evidence_doc(owner, kind="pnl_attachment", scan="infected"),
        evidence_doc(stranger, kind="pnl_attachment"),
        evidence_doc(owner, kind="milestone_evidence"),
    ):
        assert fields(send_report(dcc, startup, Q1, 1, 1, attachment_id=str(bad.pk))) == ["attachment_id"]
    good = evidence_doc(owner, kind="pnl_attachment")
    sent = send_report(dcc, startup, Q1, 1, 1, attachment_id=str(good.pk), notes="n" * 2000)
    assert sent.json()["attachment"] == {"id": str(good.pk), "filename": good.filename}


def test_dist_t07_who_reads(dcc, clock, stranger):
    startup, contract = _one(dcc, clock)
    clock.move_to(datetime(2027, 2, 12, tzinfo=UTC))
    ended = entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q1)
    document = evidence_doc(startup.owner, kind="pnl_attachment")
    row = report(dcc, startup, Q1, 5, 4, reported_net_minor=1, attachment_id=str(document.pk))
    Contract.objects.filter(pk=ended.pk).update(status="TERMINATED")
    listing, detail = f"{API}/startups/{startup.pk}/pnl", f"{API}/pnl/{row.pk}"
    download = f"{API}/files/{document.pk}/download"
    seen = api(contract.investor).get(detail)
    assert seen.status_code == 200 and seen.json()["flags"] == [] and seen.json()["reported_net_minor"] is None
    assert len(api(contract.investor).get(listing).json()["results"]) == 1
    assert api(contract.investor).get(download).status_code == 200
    assert api(startup.owner).get(detail).json()["reported_net_minor"] == 1
    for other in (ended.investor, stranger, startup_of().owner):
        assert code(api(other).get(detail)) == (404, "not_found")
        assert code(api(other).get(listing)) == (404, "not_found")
        assert api(other).get(download).status_code in (403, 404)
    assert code(post(dcc, contract.investor, f"/startups/{startup.pk}/pnl", pnl_body(Q1, 1, 1))) == (404, "not_found")


def test_dist_t08_admin_review(dcc, clock, settings):
    settings.PNL_ADMIN_REVIEW = True
    startup, contract = _one(dcc, clock)
    boss = admin(["payouts"])
    row = report(dcc, startup, Q1, 5_000_000, 4_000_000)
    assert row.status == "submitted"
    assert not OutboxEvent.objects.filter(type="pnl.accepted").exists()
    assert code(api(contract.investor).get(f"{API}/pnl/{row.pk}")) == (404, "not_found")
    assert not notifications_for(contract.investor, "pnl.submitted").exists()

    def decide(pk, **body):
        return post(dcc, boss, f"/admin/pnl/{pk}/decision", body, admin=True)

    assert fields(decide(row.pk, decision="reject")) == ["reason"]
    assert fields(decide(row.pk, decision="maybe", reason=WHY)) == ["decision"]
    refused = decide(row.pk, decision="reject", reason=WHY)
    assert refused.status_code == 200 and refused.json()["status"] == "rejected"
    assert notifications_for(startup.owner, "pnl.rejected").count() == 1
    assert code(decide(row.pk, decision="accept")) == (409, "invalid_status_transition")
    second = report(dcc, startup, Q1, 6_000_000, 4_000_000)
    assert decide(second.pk, decision="accept").json()["status"] == "accepted"
    assert OutboxEvent.objects.filter(type="pnl.accepted").count() == 1
    assert Distribution.objects.get().pnl_report_id == second.pk


def test_dist_t09_reminders(dcc, clock):
    startup, _ = _one(dcc, clock)
    end_of_due_day = datetime(2027, 4, 15, 23, 59, 59, tzinfo=UTC)

    def sweep(days):
        now = end_of_due_day - timedelta(days=days)
        clock.move_to(now)
        for _ in range(2):
            with dcc(execute=True):
                reminders.process(now)
            drain(dcc)
        return notifications_for(startup.owner, "pnl.due_reminder").count()

    assert sweep(8) == 0
    assert sweep(6.9) == 1
    assert sweep(3) == 1
    assert sweep(0.9) == 2
    clock.move_to(AFTER_Q1)
    Notification.objects.all().delete()
    report(dcc, startup, Q1, 1, 1)
    assert sweep(6) == 0 and sweep(0.5) == 0


def test_dist_t10_permission_and_leaks(dcc, clock, settings):
    settings.PNL_ADMIN_REVIEW = True
    startup, _ = _one(dcc, clock)
    row = report(dcc, startup, Q1, 7_654_321, 1_234_567, notes="secret note about money")
    refused = post(dcc, admin(["monitoring"]), f"/admin/pnl/{row.pk}/decision", {"decision": "accept"}, admin=True)
    assert code(refused) == (403, "forbidden_role")
    accepted = post(dcc, admin(["payouts"]), f"/admin/pnl/{row.pk}/decision", {"decision": "accept"}, admin=True)
    assert accepted.status_code == 200, accepted.content
    texts = [str(v) for v in AuditLog.objects.filter(action__startswith="pnl.").values()]
    texts += [str(v) for v in OutboxEvent.objects.values_list("payload", flat=True)]
    texts += [str(v) for v in Notification.objects.values_list("body", "payload")]
    for text in texts:
        for figure in ("7654321", "1234567", "6419754", "76,543", "secret note"):
            assert figure not in text


def test_dist_periods_are_calendar_periods():
    assert periods.frequency_of(date(2028, 2, 1), date(2028, 2, 29)) == "monthly"
    assert periods.frequency_of(date(2027, 2, 1), date(2027, 2, 27)) is None
    assert periods.frequency_of(date(2027, 1, 1), date(2027, 12, 31)) == "annually"
    assert periods.frequency_of(date(2027, 2, 1), date(2027, 4, 30)) is None
    before = periods.previous(periods.period_for(date(2027, 2, 5), "quarterly"))
    assert (before.start, before.end) == (date(2026, 10, 1), date(2026, 12, 31))
