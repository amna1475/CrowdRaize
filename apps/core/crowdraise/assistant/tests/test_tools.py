# mypy: ignore-errors
"""ASST-F01 tools and portfolio guardrails (docs/16-asst/tests/README.md §2, T01 to T14)."""

import time
from datetime import date, timedelta

import pytest
from django.apps import apps
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.assistant import portfolio as pf
from crowdraise.assistant import tools
from crowdraise.assistant.tests import support as s
from crowdraise.auth.tests.factories import UserFactory
from crowdraise.contracts.models import Contract
from crowdraise.deals.models import DealStatus
from crowdraise.distributions.models import PnLReport
from crowdraise.integrations.models import ProgressSnapshot
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

pytestmark = pytest.mark.django_db(transaction=True)

JIRA_TOOLS = ("jira_sprint", "jira_velocity", "jira_search")
ALL_TOOLS = (*JIRA_TOOLS, "notion_pages", "notion_milestones", "contract_status", "ledger_statement", "pnl_reports")
CONTRACT_TOOLS = ("contract_status", "ledger_statement", "pnl_reports")
SHAPE = {"tool", "startup_id", "startup_name", "ok", "data", "reason", "provider", "fetched_at", "ref"}
# The only rows a tool call may change: the live refresh (rule 5), agreed with the project owner.
SYNC_TABLES = {
    "integrations.ProgressSnapshot",
    "integrations.Integration",
    "integrations.McpGrant",
    "events.OutboxEvent",
}


def _args(name):
    return {"query": "log"} if name == "jira_search" else {}


def test_asst_t01_allowed_set_is_live_contracts_and_deals_in_progress():
    p = s.portfolio()
    ended, dropped, contracting = (s.make_startup(n) for n in ("Ended", "Dropped", "Drafting"))
    s.make_contract(p["investor"], ended, status="TERMINATED")
    s.make_deal(p["investor"], dropped, DealStatus.ABANDONED)
    s.make_deal(p["investor"], contracting, DealStatus.CONTRACTING)
    got = {x.name: x.basis for x in pf.allowed_startups(p["investor"])}
    assert got == {"Acme": "contract", "Borealis": "contract", "Cinder": "deal", "Drafting": "deal"}


def test_asst_t02_every_tool_returns_one_shape_with_values_from_the_rows():
    p = s.portfolio()
    make_report(p["a"], 1)
    bodies = {}
    for name in ALL_TOOLS:
        response = s.tool(name, p["investor"], p["a"], **_args(name))
        assert response.status_code == 200, (name, response.content)
        body = response.json()
        assert set(body) == SHAPE and body["ok"] is True, (name, body)
        assert body["tool"] == name and body["startup_name"] == "Acme" and body["fetched_at"] and body["ref"]
        bodies[name] = body["data"]
    assert bodies["jira_sprint"]["sprint_name"] == "Sprint 4" and bodies["jira_sprint"]["completion_pct"] == "40.0"
    assert bodies["jira_velocity"]["open_issues"] == 7 and len(bodies["jira_velocity"]["velocity"]) == 2
    assert bodies["notion_pages"]["page_count"] == 0
    assert all(bodies[n]["untrusted"] is True for n in (*JIRA_TOOLS, "notion_pages", "notion_milestones"))
    status = bodies["contract_status"]
    assert (
        status["status"] == "ACTIVE" and status["investment_amount_minor"] == 10_000_000 and status["overdue"] is True
    )
    assert status["milestones"][0]["title"] == "Launch"
    assert bodies["ledger_statement"]["funded_minor"] == 0 and bodies["ledger_statement"]["currency"] == "USD"


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_asst_t03_a_startup_outside_the_portfolio_is_refused_and_nothing_is_read(name, monkeypatch):
    p = s.portfolio()
    read = []
    monkeypatch.setattr(tools, "run", lambda *a, **k: read.append(a))
    response = s.tool(name, p["investor"], p["x"], **_args(name))
    assert response.status_code == 403 and response.json()["error"]["code"] == "not_in_portfolio"
    assert read == []


@pytest.mark.parametrize("name", CONTRACT_TOOLS)
def test_asst_t04_contract_tools_on_a_deal_only_startup(name):
    p = s.portfolio()
    body = s.tool(name, p["investor"], p["c"]).json()
    assert body["ok"] is False and body["reason"] == "no_contract" and body["data"] is None


@pytest.mark.parametrize(("name", "provider"), [("jira_sprint", "Jira"), ("notion_pages", "Notion")])
def test_asst_t05_missing_connection_is_a_result_not_an_error(name, provider):
    p = s.portfolio()
    response = s.tool(name, p["investor"], p["b"])
    body = response.json()
    assert response.status_code == 200 and body["ok"] is False
    assert body["reason"] == "not_connected" and body["provider"] == provider and body["data"] is None


def test_asst_t05_revoked_connection_hides_its_old_snapshot():
    p = s.portfolio()
    s.Integration.objects.filter(startup=p["a"], provider="jira").update(status="revoked")
    assert s.tool("jira_sprint", p["investor"], p["a"]).json()["reason"] == "not_connected"


def test_asst_t05_connected_without_a_snapshot_says_no_data(monkeypatch):
    p = s.portfolio()
    s.connect(p["b"], "jira")
    s.mcp().error = ProviderError("down")
    assert s.tool("jira_sprint", p["investor"], p["b"]).json()["reason"] == "no_data"


@pytest.mark.parametrize(("age", "syncs"), [(31, 1), (29, 0)])
def test_asst_t06_snapshot_older_than_30_minutes_is_refreshed_once_per_question(age, syncs):
    p = s.portfolio()
    ProgressSnapshot.objects.filter(startup=p["a"]).update(fetched_at=timezone.now() - timedelta(minutes=age))
    s.mcp().calls.clear()
    for name in JIRA_TOOLS:
        body = s.tool(name, p["investor"], p["a"], rid="question-1", **_args(name)).json()
        assert body["ok"] is True
    assert len(s.mcp().calls) == syncs


@pytest.mark.parametrize("error", [ProviderError("down"), ProviderUnavailable("mcp_jira")])
def test_asst_t07_failed_or_paused_sync_answers_with_the_old_snapshot(error):
    p = s.portfolio()
    old = timezone.now() - timedelta(minutes=45)
    ProgressSnapshot.objects.filter(startup=p["a"]).update(fetched_at=old)
    s.mcp().error = error
    body = s.tool("jira_sprint", p["investor"], p["a"]).json()
    assert body["ok"] is True and body["fetched_at"] == old.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_asst_t07_slow_sync_is_not_waited_for(monkeypatch):
    p = s.portfolio()
    old = timezone.now() - timedelta(minutes=45)
    ProgressSnapshot.objects.filter(startup=p["a"]).update(fetched_at=old)
    monkeypatch.setattr(tools, "SYNC_WAIT_SECONDS", 0.2)
    from crowdraise.integrations import sync

    monkeypatch.setattr(sync, "run", lambda *a: time.sleep(1.5))
    started = time.perf_counter()
    body = s.tool("jira_sprint", p["investor"], p["a"]).json()
    assert time.perf_counter() - started < 1.2
    assert body["fetched_at"] == old.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_asst_t47_a_paused_jira_answers_with_the_old_data_and_its_age():
    p = s.portfolio()
    old = timezone.now() - timedelta(hours=3)
    ProgressSnapshot.objects.filter(startup=p["a"]).update(fetched_at=old)
    s.mcp().error = ProviderUnavailable("mcp_jira")
    response = s.tool("jira_sprint", p["investor"], p["a"])
    body = response.json()
    assert response.status_code == 200 and (body["ok"], body["reason"]) == (True, None)
    assert body["data"]["sprint_name"] == "Sprint 4"
    assert body["fetched_at"] == old.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_asst_t08_statement_reads_only_this_investors_contract():
    p = s.portfolio()
    other = UserFactory(role=Role.INVESTOR)
    s.make_contract(other, p["a"])
    body = s.tool("ledger_statement", p["investor"], p["a"]).json()
    mine = Contract.objects.get(investor=p["investor"], startup=p["a"])
    assert body["ref"] == f"contract:{mine.pk}"


def make_report(startup, month: int, status: str = "accepted", net: int = 500_000, **changes) -> PnLReport:
    return PnLReport.objects.create(
        startup=startup,
        frequency="monthly",
        period_start=date(2025, month, 1),
        period_end=date(2025, month, 28),
        currency="USD",
        revenue_minor=max(net, 0) + 1_000_000,
        expenses_minor=1_000_000 - min(net, 0),
        net_profit_minor=net,
        status=status,
        submitted_by=startup.owner,
        **changes,
    )


def test_asst_t08_pnl_reports_returns_the_newest_eight_accepted_reports_only():
    p = s.portfolio()
    for month in range(1, 11):
        make_report(p["a"], month, notes="private founder note")
    make_report(p["a"], 11, status="submitted")
    make_report(p["a"], 12, status="rejected")
    make_report(p["x"], 1)
    body = s.tool("pnl_reports", p["investor"], p["a"]).json()
    reports = body["data"]["reports"]
    assert [r["period_start"] for r in reports] == [f"2025-{m:02d}-01" for m in range(10, 2, -1)]
    assert reports[0] == {
        "period_start": "2025-10-01",
        "period_end": "2025-10-28",
        "frequency": "monthly",
        "currency": "USD",
        "revenue_minor": 1_500_000,
        "expenses_minor": 1_000_000,
        "net_profit_minor": 500_000,
    }
    newest = PnLReport.objects.get(startup=p["a"], period_start=date(2025, 10, 1))
    assert body["ok"] is True and body["ref"] == f"pnl_report:{newest.pk}"


def test_asst_t08_pnl_reports_needs_a_contract_and_the_portfolio():
    p = s.portfolio()
    make_report(p["c"], 1)
    make_report(p["x"], 1)
    deal_only = s.tool("pnl_reports", p["investor"], p["c"]).json()
    assert (deal_only["ok"], deal_only["reason"], deal_only["data"]) == (False, "no_contract", None)
    assert s.tool("pnl_reports", p["investor"], p["x"]).status_code == 403


def test_asst_t08_pnl_reports_with_nothing_accepted_is_an_empty_list():
    p = s.portfolio()
    make_report(p["a"], 1, status="submitted")
    body = s.tool("pnl_reports", p["investor"], p["a"]).json()
    assert (body["ok"], body["data"]["reports"], body["ref"]) == (True, [], None)


def test_asst_t09_token_rules():
    p = s.portfolio()
    url = f"{s.TOOLS}/jira_sprint"
    query = {"investor_id": str(p["investor"].pk), "startup_id": str(p["a"].pk)}
    other = s.service_client(p["x"].owner_id).get(url, query)
    assert other.status_code == 403 and other.json()["error"]["code"] == "forbidden"
    assert APIClient().get(url, query).status_code == 401
    assert s.service_client(p["investor"].pk, iss="realtime").get(url, query).status_code == 403
    user = APIClient()
    from crowdraise.contracts.tests.helpers import client_for

    assert client_for(p["investor"]).get(url, query).status_code == 401
    user.credentials(HTTP_AUTHORIZATION="Bearer not.a.token")
    assert user.get(url, query).status_code == 401
    # a service token opens no public route
    assert s.service_client(p["investor"].pk).get("/api/v1/integrations/connections").status_code == 401


def test_asst_t10_only_an_active_investor():
    p = s.portfolio()
    founder = p["a"].owner
    assert s.tool("jira_sprint", founder, p["a"]).status_code == 403
    User.objects.filter(pk=p["investor"].pk).update(status=UserStatus.SUSPENDED)
    assert s.tool("jira_sprint", p["investor"], p["a"]).status_code == 403


@pytest.mark.parametrize("verb", ["post", "put", "patch", "delete"])
def test_asst_t11_tools_are_get_only(verb):
    p = s.portfolio()
    client = s.service_client(p["investor"].pk)
    assert getattr(client, verb)(f"{s.TOOLS}/jira_sprint").status_code == 405


def test_asst_t11_unknown_tool_unknown_argument_and_bad_ids():
    p = s.portfolio()
    assert s.tool("drop_tables", p["investor"], p["a"]).status_code == 404
    assert s.tool("jira_sprint", p["investor"], p["a"], query="x").status_code == 400
    assert s.tool("jira_sprint", p["investor"], p["a"], limit="5").status_code == 400
    assert s.tool("jira_sprint", p["investor"], "not-a-uuid").status_code == 400
    assert s.tool("jira_search", p["investor"], p["a"]).status_code == 400  # query is required


def _state():
    skip = {"sessions", "contenttypes", "auth"}
    return {
        m._meta.label: list(m._default_manager.order_by("pk").values())
        for m in apps.get_models()
        if m._meta.managed and m._meta.app_label not in skip
    }


def test_asst_t12_tools_write_nothing_when_the_snapshots_are_fresh():
    p = s.portfolio()
    before = _state()
    for startup in (p["a"], p["b"], p["c"], p["x"]):
        for name in ALL_TOOLS:
            s.tool(name, p["investor"], startup, **_args(name))
    assert _state() == before


def test_asst_t12_a_refresh_changes_only_the_sync_tables():
    p = s.portfolio()
    ProgressSnapshot.objects.update(fetched_at=timezone.now() - timedelta(minutes=40))
    before = _state()
    for name in ALL_TOOLS:
        s.tool(name, p["investor"], p["a"], **_args(name))
    changed = {label for label, rows in _state().items() if rows != before[label]}
    assert changed and changed <= SYNC_TABLES


def test_asst_t13_search_is_literal_and_capped():
    p = s.portfolio()
    issue = {"status": "To Do", "assignee_name": None, "updated_at": "2026-12-01T00:00:00Z", "url": None}
    items = [{"key": f"A-{i}", "summary": f"Login bug {i}", **issue} for i in range(50)]
    items.append({"key": "A-99", "summary": "100% done_ok", **issue})
    ProgressSnapshot.objects.filter(startup=p["a"], provider="jira").update(items=items)

    def found(query):
        body = s.tool("jira_search", p["investor"], p["a"], query=query).json()
        return [i["key"] for i in body["data"]["issues"]]

    assert len(found("LOGIN")) == 20
    assert found("100%") == ["A-99"] and found("done_ok") == ["A-99"]
    assert found("' OR 1=1 --") == [] and found("%") == ["A-99"]


@pytest.mark.parametrize("name", ALL_TOOLS)
def test_asst_t14_query_count_does_not_grow_with_the_data(name):
    p = s.portfolio()

    def count():
        with CaptureQueriesContext(connection) as queries:
            assert s.tool(name, p["investor"], p["a"], **_args(name)).status_code == 200
        return len(queries)

    first = count()
    for _ in range(19):
        s.snapshot(p["a"], "jira")
        s.snapshot(p["a"], "notion")
    assert count() == first


def test_asst_t46_portfolio_require_raises_for_another_startup():
    p = s.portfolio()
    with pytest.raises(DomainError) as error:
        pf.require(p["investor"], p["x"].pk, "jira_sprint")
    assert error.value.code == "not_in_portfolio" and error.value.status == 403


def test_asst_t21_portfolio_lists_other_startup_names_for_the_code_check():
    p = s.portfolio()
    query = {"investor_id": str(p["investor"].pk)}
    body = s.service_client(p["investor"].pk).get("/internal/assistant/portfolio", query).json()
    assert [(x["name"], x["basis"]) for x in body["startups"]] == [
        ("Acme", "contract"),
        ("Borealis", "contract"),
        ("Cinder", "deal"),
    ]
    assert body["other_startup_names"] == ["Xenon"]
