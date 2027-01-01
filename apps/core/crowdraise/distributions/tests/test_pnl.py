# mypy: ignore-errors
"""DIST-F01: P&L report submission, listing, admin review and reminders (DIST-T01 … T10)."""

from datetime import UTC, datetime
from typing import Any

import pytest
from django.utils import timezone

from crowdraise.audit.models import AuditLog
from crowdraise.contracts.models import Contract
from crowdraise.distributions import reminders
from crowdraise.distributions.models import PnLReport
from crowdraise.events.models import OutboxEvent
from crowdraise.files import services as files
from crowdraise.notifications.models import Notification
from crowdraise.platform.errors import DomainError

from .support import (
    ACTIVATED,
    API,
    EQUITY,
    EQUITY_DIST,
    NOW,
    Q1,
    admin,
    api,
    at,
    document,
    drain,
    entitled_contract,
    make_founder,
    make_investor,
    make_startup,
    notifications_for,
    post,
    report,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


@pytest.fixture
def startup(dcc: Any) -> Any:
    with at(ACTIVATED):
        s = make_startup()
        entitled_contract(dcc, s)
    with at(NOW):
        yield s


def events_of(type_: str) -> int:
    return OutboxEvent.objects.filter(type=type_).count()


def error(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def field(response: Any, name: str) -> bool:
    return error(response) == (400, "validation_error") and name in response.json()["error"]["details"]["fields"]


def test_dist_t01_quarterly_report_is_accepted_and_announced_once(dcc: Any, startup: Any) -> None:
    investor = Contract.objects.get(startup=startup).investor
    response = report(dcc, startup, revenue=3_000_000, expenses=1_200_000)

    assert response.status_code == 201, response.content
    data = response.json()
    assert (data["status"], data["frequency"], data["net_profit_minor"]) == ("accepted", "quarterly", 1_800_000)
    assert events_of("pnl.submitted") == 1
    assert events_of("pnl.accepted") == 1
    assert notifications_for(investor, "pnl.submitted").count() == 1


def test_dist_t02_same_key_replays_and_new_key_is_refused(dcc: Any, startup: Any) -> None:
    first = report(dcc, startup, key="pnl-q1")
    again = report(dcc, startup, key="pnl-q1")
    other = report(dcc, startup)

    assert (again.status_code, again.json()) == (201, first.json())
    assert error(other) == (409, "pnl_period_exists")
    assert PnLReport.objects.count() == 1


def test_dist_t03_period_rules(dcc: Any, startup: Any) -> None:
    assert field(report(dcc, startup, period=("2027-01-01", "2027-02-14")), "period_end")
    assert field(report(dcc, startup, period=("2027-04-01", "2027-06-30")), "period_end")
    assert error(report(dcc, startup, period=("2027-03-01", "2027-03-31"))) == (409, "no_distribution_contract")


@pytest.mark.parametrize(
    "terms",
    [{"instrument": "safe", "valuation_cap": 1_000_000_000}, {"instrument": "convertible_note"}, EQUITY],
    ids=["safe", "note", "equity-without-distribution-terms"],
)
def test_dist_t04_contracts_without_a_distribution_term(dcc: Any, terms: dict) -> None:
    with at(ACTIVATED):
        startup = make_startup()
        entitled_contract(dcc, startup, terms)
    with at(NOW):
        assert error(report(dcc, startup)) == (409, "no_distribution_contract")


def test_dist_t05_monthly_and_quarterly_series_are_separate(dcc: Any, startup: Any) -> None:
    with at(ACTIVATED):
        entitled_contract(dcc, startup, {**EQUITY_DIST, "distribution_frequency": "monthly"})

    assert report(dcc, startup, period=("2027-03-01", "2027-03-31")).status_code == 201
    assert report(dcc, startup, period=Q1).status_code == 201


@pytest.mark.parametrize(
    ("name", "changes"),
    [
        ("currency", {"currency": "EUR"}),
        ("revenue_minor", {"revenue": -1}),
        ("revenue_minor", {"revenue": 10.0}),
        ("expenses_minor", {"expenses": "100"}),
        ("notes", {"notes": "x" * 2001}),
    ],
)
def test_dist_t06_field_validation(dcc: Any, startup: Any, name: str, changes: dict) -> None:
    payload = {"revenue": 100, "expenses": 50, **changes}
    assert field(report(dcc, startup, **payload), name)


def test_dist_t06_attachment_must_be_the_founders_clean_pnl_file(dcc: Any, startup: Any) -> None:
    bad = [
        document(startup.owner, scan="infected"),
        document(make_founder()),
        document(startup.owner, kind="milestone_evidence"),
    ]
    for doc in bad:
        assert field(report(dcc, startup, attachment_id=str(doc.pk)), "attachment_id")
    assert report(dcc, startup, attachment_id=str(document(startup.owner).pk)).status_code == 201


def test_dist_t07_only_the_founder_and_current_investors_can_read(dcc: Any, startup: Any) -> None:
    investor = Contract.objects.get(startup=startup).investor
    with at(ACTIVATED):
        ended = entitled_contract(dcc, startup)
    Contract.objects.filter(pk=ended.pk).update(status="TERMINATED")
    doc = document(startup.owner)
    report_id = report(dcc, startup, attachment_id=str(doc.pk)).json()["id"]
    urls = (f"{API}/pnl/{report_id}", f"{API}/startups/{startup.pk}/pnl")

    for url in urls:
        assert api(startup.owner).get(url).status_code == 200
        assert api(investor).get(url).status_code == 200
        for outsider in (ended.investor, make_investor(), make_founder()):
            assert error(api(outsider).get(url)) == (404, "not_found")
    assert api(investor).get(urls[1]).json()["results"][0]["id"] == report_id
    assert error(report(dcc, startup, user=make_founder())) == (404, "not_found")
    assert files.get_for_user(doc.pk, investor).pk == doc.pk  # the attachment follows the report
    with pytest.raises(DomainError):
        files.get_for_user(doc.pk, ended.investor)


def test_dist_t08_admin_review(dcc: Any, settings: Any, startup: Any) -> None:
    settings.PNL_ADMIN_REVIEW = True
    investor = Contract.objects.get(startup=startup).investor
    reviewer = admin(["payouts"])
    first = report(dcc, startup).json()
    decide = f"/admin/pnl/{first['id']}/decision"

    assert first["status"] == "submitted"
    assert events_of("pnl.accepted") == 0
    assert not notifications_for(investor, "pnl.submitted").exists()
    assert error(api(investor).get(f"{API}/pnl/{first['id']}")) == (404, "not_found")
    assert field(post(dcc, reviewer, decide, {"decision": "reject"}, admin=True), "reason")

    rejected = post(dcc, reviewer, decide, {"decision": "reject", "reason": "The figures are wrong."}, admin=True)
    assert rejected.json()["status"] == "rejected"
    assert AuditLog.objects.get(action="pnl.decided").data["reason"] == "The figures are wrong."
    assert events_of("pnl.accepted") == 0

    second = report(dcc, startup).json()
    accepted = post(dcc, reviewer, f"/admin/pnl/{second['id']}/decision", {"decision": "accept"}, admin=True)
    assert accepted.json()["status"] == "accepted"
    assert events_of("pnl.accepted") == 1
    assert notifications_for(investor, "pnl.submitted").count() == 1
    again = post(dcc, reviewer, f"/admin/pnl/{second['id']}/decision", {"decision": "accept"}, admin=True)
    assert error(again) == (409, "invalid_status_transition")


def _sweep(dcc: Any, day: int) -> int:
    """Run the sweep twice on April `day` 2027; returns how many reminders now exist."""
    with dcc(execute=True):
        reminders.process(datetime(2027, 4, day, 9, tzinfo=UTC))
        reminders.process(datetime(2027, 4, day, 10, tzinfo=UTC))
    drain(dcc)
    return Notification.objects.filter(type="pnl.due_reminder").count()


def test_dist_t09_reminders_at_seven_days_and_one_day(dcc: Any, startup: Any) -> None:
    # Q1 ends March 31, so with 15 days of grace it is due April 15.
    assert [_sweep(dcc, day) for day in (7, 8, 14)] == [0, 1, 2]
    assert set(Notification.objects.filter(type="pnl.due_reminder").values_list("user_id", flat=True)) == {
        startup.owner_id
    }


def test_dist_t09_no_reminder_once_the_report_exists(dcc: Any, startup: Any) -> None:
    assert report(dcc, startup).status_code == 201
    assert [_sweep(dcc, day) for day in (8, 14)] == [0, 0]


def test_dist_t10_permission_and_no_figures_in_records(dcc: Any, settings: Any, startup: Any, json_logs: list) -> None:
    settings.PNL_ADMIN_REVIEW = True
    made = report(dcc, startup, revenue=987_654_321, expenses=123_456_789, notes="PRIVATE-NOTE").json()
    response = post(dcc, admin(["kyc"]), f"/admin/pnl/{made['id']}/decision", {"decision": "accept"}, admin=True)
    assert error(response) == (403, "forbidden_role")
    post(dcc, admin(["payouts"]), f"/admin/pnl/{made['id']}/decision", {"decision": "accept"}, admin=True)

    records = [str(r) for r in AuditLog.objects.values_list("data", flat=True)]
    records += [str(p) for p in OutboxEvent.objects.values_list("payload", flat=True)]
    records += [str(line) for line in json_logs]
    records += [f"{b} {p}" for b, p in Notification.objects.values_list("body", "payload")]
    for text in records:
        for secret in ("987654321", "123456789", "864197532", "PRIVATE-NOTE"):
            assert secret not in text, text
    assert timezone.now() > ACTIVATED
