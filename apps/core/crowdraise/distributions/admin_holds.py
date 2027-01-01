"""The rules an Admin decision on a payout hold must pass over HTTP (ADMN-F11), and what the queue shows.

`payout_holds` only carries a decision out, so that later deciders (the dispute decision, ADMN-F08) can use it too.
"""

from typing import Any
from uuid import UUID

from django.db import transaction

from crowdraise.accounts.models import User
from crowdraise.distributions import constants as c
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import DistributionAllocation, PayoutHold
from crowdraise.milestones.models import Release
from crowdraise.platform import settings_service
from crowdraise.platform.errors import DomainError

SOURCE_SUSPENSION = "suspension"


def get(hold_id: str) -> PayoutHold:
    try:
        key = UUID(hold_id)
    except ValueError:
        key = None
    hold = PayoutHold.objects.filter(pk=key).first() if key else None
    if hold is None:
        raise DomainError("not_found", "Not found.", 404)
    return hold


def rows(holds: list[PayoutHold]) -> list[dict[str, Any]]:
    """Each hold with what it is about; `target_id` points at a different table per scope."""

    def targets(scope: str) -> list[UUID]:
        return [h.target_id for h in holds if h.scope == scope]

    allocations = {
        a.pk: a
        for a in DistributionAllocation.objects.filter(pk__in=targets(c.SCOPE_ALLOCATION)).select_related(
            "distribution__pnl_report"
        )
    }
    releases = {r.pk: r for r in Release.objects.filter(pk__in=targets(c.SCOPE_RELEASE)).select_related("contract")}
    result = []
    for hold in holds:
        allocation, release = allocations.get(hold.target_id), releases.get(hold.target_id)
        row: dict[str, Any] = {
            name: getattr(hold, name)
            for name in (
                "id",
                "scope",
                "target_id",
                "source",
                "reason",
                "reason_code",
                "status",
                "original_amount_minor",
                "corrected_amount_minor",
                "dispute_id",
                "created_at",
                "decided_at",
                "decision_reason",
            )
        }
        row.update(
            amount_minor=None,
            currency=None,
            affected_user_id=None,
            distribution_id=None,
            pnl_report_id=None,
            flags=[],
        )
        if allocation is not None:
            report = allocation.distribution.pnl_report
            row.update(
                amount_minor=allocation.amount_minor,
                currency=allocation.distribution.currency,
                affected_user_id=allocation.investor_id,
                distribution_id=allocation.distribution_id,
                pnl_report_id=report.pk,
                flags=report.flags,
            )
        elif release is not None:
            row.update(
                amount_minor=release.net_minor,
                currency=release.currency,
                affected_user_id=release.contract.founder_id,
            )
        elif hold.scope == c.SCOPE_USER:
            row.update(affected_user_id=hold.target_id)
        result.append(row)
    return result


def _check_sources(holds: list[PayoutHold]) -> None:
    """A dispute or suspension hold ends with its own decision, not here (ADMN-A39)."""
    if any(h.source == c.SOURCE_DISPUTE for h in holds):
        raise DomainError("dispute_open", "This payment is in dispute. It ends with the dispute decision.", 409)
    suspensions = [h for h in holds if h.source == SOURCE_SUSPENSION]
    for row in rows(suspensions):
        user = User.objects.filter(pk=row["affected_user_id"]).only("status").first()
        # An unknown user can't be shown to be reinstated, so the hold stays.
        if user is None or user.status == "suspended":
            raise DomainError("user_suspended", "This account is suspended. Reinstate it first.", 409)


def release(hold: PayoutHold, *, actor: User, reason: str) -> PayoutHold:
    """Releasing closes only this hold, so only its own source matters."""
    if hold.status == c.HOLD_ACTIVE:
        _check_sources([hold])
    return payout_holds.release(hold, actor=actor, reason=reason)


@transaction.atomic
def correct(hold: PayoutHold, *, amount_minor: int, actor: User, reason: str) -> PayoutHold:
    """A correction closes every hold on the payment, so all of them must allow it. The allocation is locked first,
    which stops a new hold or another decision until this one is done."""
    if hold.scope == c.SCOPE_ALLOCATION:
        locked = payout_holds.lock_allocation(hold.target_id)
        holds = payout_holds.active_for(hold.scope, hold.target_id)
        if locked is not None and any(h.pk == hold.pk for h in holds):
            distribution, allocation = locked
            _check_sources(holds)
            _check_threshold(max(allocation.amount_minor, amount_minor), distribution.currency)
    return payout_holds.correct(hold, amount_minor=amount_minor, actor=actor, reason=reason)


def _check_threshold(amount_minor: int, currency: str) -> None:
    """SEC-10: above the threshold a second Admin must agree. That approval step (ADMN-F03) is not built, so such a
    correction is refused here. A currency without a threshold always needs it."""
    threshold = settings_service.get("dual_approval_amount_minor").get(currency)
    if threshold is None or amount_minor > threshold:
        raise DomainError(
            "second_approval_required",
            "A correction of this size needs a second Admin, which is not available yet.",
            409,
            {"threshold_minor": threshold, "currency": currency},
        )
