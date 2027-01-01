"""The assistant's read-only tools (ASST-F01). Callers check the portfolio first (`portfolio.require`).

No tool changes business data. The one write is the live refresh of a progress snapshot older than 30 minutes
(module rule 2), done by the existing `integrations.sync`.
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog
from django.core.cache import cache
from django.db import connections
from django.utils import timezone

from crowdraise.assistant.portfolio import CONTRACT, PortfolioStartup
from crowdraise.contracts import constants as contract_states
from crowdraise.contracts.models import Contract
from crowdraise.distributions import constants as dist_states
from crowdraise.distributions.models import PnLReport
from crowdraise.integrations import constants as c
from crowdraise.integrations import progress, sync
from crowdraise.integrations.models import Integration, ProgressSnapshot
from crowdraise.milestones import constants as milestone_states
from crowdraise.milestones import statements
from crowdraise.milestones.models import Milestone

logger = structlog.get_logger(__name__)

SYNC_WAIT_SECONDS = 10.0
SYNC_COOLDOWN_SECONDS = 60  # one refresh per integration, so one per provider and question
POLL_SECONDS = 0.1
MAX_SEARCH_RESULTS = 20
MAX_REPORTS = 8


@dataclass(frozen=True)
class Outcome:
    data: dict[str, Any] | None = None
    fetched_at: datetime | None = None
    ref: str | None = None
    reason: str | None = None
    provider: str | None = None


@dataclass(frozen=True)
class Tool:
    fn: Callable[..., Outcome]
    needs: str  # "any" (contract or deal) | "contract"
    args: frozenset[str] = field(default_factory=frozenset)


# ---- Jira and Notion ---------------------------------------------------------------------------------------


def _sync_in_thread(integration_id: UUID, done_key: str) -> None:
    try:
        sync.run(integration_id, "assistant")
    except Exception:
        logger.exception("assistant.sync_failed", integration_id=str(integration_id))
    finally:
        cache.set(done_key, "done", SYNC_COOLDOWN_SECONDS)
        connections.close_all()


def _refresh(integration: Integration) -> None:
    """Sync once, and wait at most `SYNC_WAIT_SECONDS`. Calls that arrive while it runs wait for the same sync."""
    started_key = f"assistant:sync:{integration.pk}"
    done_key = f"{started_key}:done"
    deadline = time.monotonic() + SYNC_WAIT_SECONDS
    if cache.add(started_key, "1", SYNC_COOLDOWN_SECONDS):
        cache.delete(done_key)
        thread = threading.Thread(target=_sync_in_thread, args=(integration.pk, done_key), daemon=True)
        thread.start()
        thread.join(SYNC_WAIT_SECONDS)
        return
    while cache.get(done_key) is None and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)


def _latest(startup_id: UUID, provider: str) -> ProgressSnapshot | None:
    return ProgressSnapshot.objects.filter(startup_id=startup_id, provider=provider).order_by("-fetched_at").first()


def _from_snapshot(
    provider: str, shape: Callable[[ProgressSnapshot, dict[str, Any]], dict[str, Any]]
) -> Callable[..., Outcome]:
    def tool(startup: PortfolioStartup, investor: Any, args: dict[str, str]) -> Outcome:
        name = c.PROVIDER_NAMES[provider]
        integration = Integration.objects.filter(startup_id=startup.id, provider=provider).first()
        if integration is None or integration.status == c.REVOKED:
            return Outcome(reason="not_connected", provider=name)
        row = _latest(startup.id, provider)
        stale = row is None or timezone.now() - row.fetched_at > progress.STALE_AFTER
        if stale and integration.status == c.CONNECTED and integration.resources:
            _refresh(integration)
            row = _latest(startup.id, provider)
        if row is None:
            return Outcome(reason="no_data", provider=name)
        data = {**shape(row, args), "untrusted": True}
        return Outcome(data=data, fetched_at=row.fetched_at, ref=f"snapshot:{row.pk}", provider=name)

    return tool


def _sprint(row: ProgressSnapshot, args: dict[str, str]) -> dict[str, Any]:
    block = progress.for_assistant(row.startup_id)
    keys = ("sprint_name", "sprint_start", "sprint_end", "completion_pct", "completion_basis")
    return {**{k: block["jira"][k] for k in keys}, "indicator": block["indicator"]}


def _velocity(row: ProgressSnapshot, args: dict[str, str]) -> dict[str, Any]:
    m = row.metrics
    return {
        "velocity": m.get("velocity", []),
        "open_issues": m.get("open_issues", 0),
        "blockers": m.get("blockers", []),
    }


def _search(row: ProgressSnapshot, args: dict[str, str]) -> dict[str, Any]:
    wanted = args["query"].casefold()
    matches = [i for i in row.items if wanted in str(i.get("summary", "")).casefold()]
    keys = ("key", "summary", "status", "updated_at")
    return {"issues": [{k: i.get(k) for k in keys} for i in matches[:MAX_SEARCH_RESULTS]]}


def _pages(row: ProgressSnapshot, args: dict[str, str]) -> dict[str, Any]:
    return {"page_count": row.metrics.get("page_count", 0), "pages_by_status": row.metrics.get("pages_by_status", {})}


def _notes(row: ProgressSnapshot, args: dict[str, str]) -> dict[str, Any]:
    return {"milestone_notes": row.metrics.get("milestone_notes", [])}


# ---- contract, P&L and ledger (live Core data) ------------------------------------------------------------------


def _contract(startup: PortfolioStartup, investor: Any) -> Contract:
    """The investor's own live contract on the startup (at most one per deal; the newest if several)."""
    return (
        Contract.objects.filter(investor=investor, startup_id=startup.id)
        .exclude(status__in=contract_states.TERMINAL)
        .order_by("-created_at")[:1]
        .get()
    )


def _contract_status(startup: PortfolioStartup, investor: Any, args: dict[str, str]) -> Outcome:
    contract = _contract(startup, investor)
    now = timezone.now()
    milestones = [
        {
            "seq": m.seq,
            "title": m.title,
            "status": m.status,
            "due_at": progress._iso(m.due_at),
            "release_amount_minor": m.release_amount_minor,
            "overdue": m.status not in milestone_states.CLOSED and m.due_at < now,
        }
        for m in Milestone.objects.filter(contract=contract).order_by("seq")
    ]
    data = {
        "status": contract.status,
        "investment_amount_minor": contract.terms_snapshot.get("investment_amount"),
        "currency": contract.currency,
        "milestones": milestones,
        "overdue": any(m["overdue"] for m in milestones),
    }
    return Outcome(data=data, fetched_at=now, ref=f"contract:{contract.pk}")


def _pnl_reports(startup: PortfolioStartup, investor: Any, args: dict[str, str]) -> Outcome:
    """The newest accepted reports, figures only: the founder's notes and the review stay out."""
    rows = list(
        PnLReport.objects.filter(startup_id=startup.id, status=dist_states.PNL_ACCEPTED).order_by(
            "-period_start", "-created_at"
        )[:MAX_REPORTS]
    )
    reports = [
        {
            "period_start": row.period_start.isoformat(),
            "period_end": row.period_end.isoformat(),
            "frequency": row.frequency,
            "currency": row.currency,
            "revenue_minor": row.revenue_minor,
            "expenses_minor": row.expenses_minor,
            "net_profit_minor": row.net_profit_minor,
        }
        for row in rows
    ]
    ref = f"pnl_report:{rows[0].pk}" if rows else None
    return Outcome(data={"reports": reports}, fetched_at=timezone.now(), ref=ref)


def _ledger_statement(startup: PortfolioStartup, investor: Any, args: dict[str, str]) -> Outcome:
    contract = _contract(startup, investor)
    data = {**statements.totals(contract), "currency": contract.currency}
    return Outcome(data=data, fetched_at=timezone.now(), ref=f"contract:{contract.pk}")


TOOLS: dict[str, Tool] = {
    "jira_sprint": Tool(_from_snapshot(c.JIRA, _sprint), "any"),
    "jira_velocity": Tool(_from_snapshot(c.JIRA, _velocity), "any"),
    "jira_search": Tool(_from_snapshot(c.JIRA, _search), "any", frozenset({"query"})),
    "notion_pages": Tool(_from_snapshot(c.NOTION, _pages), "any"),
    "notion_milestones": Tool(_from_snapshot(c.NOTION, _notes), "any"),
    "contract_status": Tool(_contract_status, CONTRACT),
    "ledger_statement": Tool(_ledger_statement, CONTRACT),
    "pnl_reports": Tool(_pnl_reports, CONTRACT),
}


def run(name: str, startup: PortfolioStartup, investor: Any, args: dict[str, str]) -> dict[str, Any]:
    """One tool result: `{tool, startup_id, startup_name, ok, data, reason, provider, fetched_at, ref}`."""
    started = time.perf_counter()
    tool = TOOLS[name]
    if tool.needs == CONTRACT and startup.basis != CONTRACT:
        outcome = Outcome(reason="no_contract")
    else:
        outcome = tool.fn(startup, investor, args)
    logger.info(
        "assistant.tool",
        tool=name,
        arg_names=sorted(args),  # values can come from the question; the stored call log has them
        user_id=str(investor.pk),
        startup_id=str(startup.id),
        ok=outcome.reason is None,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return {
        "tool": name,
        "startup_id": str(startup.id),
        "startup_name": startup.name,
        "ok": outcome.reason is None,
        "data": outcome.data,
        "reason": outcome.reason,
        "provider": outcome.provider,
        "fetched_at": progress._iso(outcome.fetched_at),
        "ref": outcome.ref,
    }
