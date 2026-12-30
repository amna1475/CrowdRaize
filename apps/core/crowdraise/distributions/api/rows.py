"""What each viewer may see of a report and a distribution. The only place that builds these responses."""

from collections import defaultdict
from typing import Any
from uuid import UUID

from crowdraise.accounts.models import User
from crowdraise.distributions import challenges, funding, reports, services
from crowdraise.distributions import constants as c
from crowdraise.distributions.api.serializers import places
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold, PnLReport

OWN_WORDS = (c.SRC_CHALLENGE, c.SRC_DISPUTE)


def report_row(report: PnLReport, *, investor_view: bool) -> dict[str, Any]:
    document = report.attachment
    return {
        "id": report.pk,
        "startup_id": report.startup_id,
        "frequency": report.frequency,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "currency": report.currency,
        "revenue_minor": report.revenue_minor,
        "expenses_minor": report.expenses_minor,
        "net_profit_minor": report.net_profit_minor,
        "status": report.status,
        "notes": report.notes,
        "attachment": {"id": document.pk, "filename": document.filename} if document is not None else None,
        "submitted_at": report.created_at,
        "reported_net_minor": None if investor_view else report.reported_net_minor,
        "flags": [] if investor_view else report.flags,
        "review_reason": "" if investor_view else report.review_reason,
    }


def _viewer(user: User, owner_id: UUID, *, is_admin: bool) -> str:
    if owner_id == user.pk:
        return "founder"
    return "admin" if is_admin else "investor"


def distribution_rows(user: User, page: list[Distribution]) -> list[dict[str, Any]]:
    """List rows; two queries for a page of any size."""
    admin = reports.is_payouts_admin(user)
    mine: dict[UUID, int] = defaultdict(int)
    own = DistributionAllocation.objects.filter(distribution__in=page, investor=user)
    for distribution_id, amount in own.values_list("distribution_id", "amount_minor"):
        mine[distribution_id] += amount
    return [_header(row, _viewer(user, row.startup.owner_id, is_admin=admin), mine.get(row.pk)) for row in page]


def _header(distribution: Distribution, viewer: str, my_amount: int | None) -> dict[str, Any]:
    report = distribution.pnl_report
    return {
        "id": distribution.pk,
        "startup_id": distribution.startup_id,
        "startup_name": distribution.startup.name,
        "pnl_report_id": report.pk,
        "frequency": report.frequency,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "currency": distribution.currency,
        "status": distribution.status,
        "created_at": distribution.created_at,
        "completed_at": distribution.completed_at,
        "viewer_role": viewer,
        "distributable_minor": None if viewer == "investor" else distribution.distributable_minor,
        "my_amount_minor": my_amount if viewer == "investor" else None,
    }


def distribution_detail(user: User, distribution: Distribution) -> dict[str, Any]:
    viewer = _viewer(user, distribution.startup.owner_id, is_admin=reports.is_payouts_admin(user))
    full = viewer != "investor"
    allocations = list(services.allocations_for(user, distribution))
    holds: dict[UUID, list[PayoutHold]] = defaultdict(list)
    for hold in PayoutHold.objects.filter(
        scope=c.SCOPE_ALLOCATION, target_id__in=[a.pk for a in allocations], status=c.HOLD_ACTIVE
    ).order_by("created_at"):
        holds[hold.target_id].append(hold)
    return {
        **_header(distribution, viewer, None if full else sum(a.amount_minor for a in allocations)),
        "challenge_ends_at": challenges.window_ends_at(distribution),
        "approved_at": distribution.approved_at,
        "funded_at": distribution.funded_at,
        "payment": _payment(distribution, viewer) if full else None,
        "workings": distribution.workings if full else None,
        "allocations": [_allocation(user, distribution, a, holds[a.pk], full=full) for a in allocations],
        "refunds": [
            {"id": r.pk, "amount_minor": r.amount_minor, "status": r.status, "created_at": r.created_at}
            for r in (distribution.refunds.order_by("created_at") if full else [])
        ],
    }


def _payment(distribution: Distribution, viewer: str) -> dict[str, Any] | None:
    if not distribution.funding_provider_ref and not distribution.payment_failure:
        return None
    payable = viewer == "founder" and distribution.status == c.FUNDING and not funding.is_processing(distribution)
    return {
        "processing_cost_minor": distribution.processing_cost_minor,
        "total_due_minor": distribution.total_due_minor,
        "url": distribution.funding_link_url if payable else "",
        "expires_at": distribution.funding_expires_at,
        "processing": funding.is_processing(distribution),
        "failure": distribution.payment_failure,
    }


def _allocation(
    user: User, distribution: Distribution, row: DistributionAllocation, holds: list[PayoutHold], *, full: bool
) -> dict[str, Any]:
    return {
        "id": row.pk,
        "contract_id": row.contract_id,
        "investor_id": row.investor_id,
        "investor_name": row.investor.full_name,
        "instrument": str((row.contract.terms_snapshot or {}).get("instrument") or ""),
        "share_pct": places(row.share, 2),
        "ratio_pct": places(row.ratio_pct, 2),
        "amount_minor": row.amount_minor,
        "status": row.status,
        "waiting_reason": row.waiting_reason,
        "sent_at": row.sent_at,
        "can_challenge": row.investor_id == user.pk and challenges.can_challenge(distribution, row, holds),
        "holds": [_hold(user, hold, full=full) for hold in holds],
    }


def _hold(user: User, hold: PayoutHold, *, full: bool) -> dict[str, Any]:
    """An investor sees that their payment is under review and, for a hold they started, their own words."""
    shown = full or (hold.source in OWN_WORDS and hold.created_by_id == user.pk)
    return {
        "id": hold.pk,
        "source": hold.source if shown else None,
        "reason": hold.reason if shown else "",
        "created_at": hold.created_at,
    }
