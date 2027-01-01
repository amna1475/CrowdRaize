"""Payout holds (DIST-F04, FR14.1.13). One table for every kind of payout; each module asks `active_for`.

An allocation is `held` while it has at least one active hold. Lock order: distribution, allocation, hold.
"""

import logging
from collections.abc import Iterable
from uuid import UUID

from django.db import transaction
from django.db.models import QuerySet, Sum
from django.utils import timezone

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import constants as c
from crowdraise.distributions import funding
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold
from crowdraise.notifications import notify
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)

# Once the founder has paid, a correction may only lower an amount.
FUNDED = (c.EXECUTING, c.COMPLETED, c.PARTIALLY_FAILED)
_TEXT = {
    "payout.held": ("A distribution payment is on hold for review.", "Your distribution payment is under review."),
    "payout.released": (
        "A hold on a distribution payment was released.",
        "The review of your distribution payment is over.",
    ),
    "payout.corrected": (
        "A held distribution payment was corrected.",
        "Your distribution payment was reviewed and its amount changed.",
    ),
}


def _invalid(field: str, message: str) -> DomainError:
    return DomainError("validation_error", "Some fields are invalid.", 400, {"fields": {field: [message]}})


def not_challengeable() -> DomainError:
    return DomainError("allocation_not_challengeable", "This payment can no longer be held.", 409)


def lock_allocation(allocation_id: UUID) -> tuple[Distribution, DistributionAllocation] | None:
    """The distribution then the allocation, locked (inside a transaction)."""
    distribution_id = (
        DistributionAllocation.objects.filter(pk=allocation_id).values_list("distribution_id", flat=True).first()
    )
    if distribution_id is None:
        return None
    distribution = (
        Distribution.objects.select_for_update(of=("self",)).select_related("startup").get(pk=distribution_id)
    )
    return distribution, DistributionAllocation.objects.select_for_update().get(pk=allocation_id)


def active_for(scope: str, target_id: UUID) -> list[PayoutHold]:
    return list(PayoutHold.objects.filter(scope=scope, target_id=target_id, status=c.HOLD_ACTIVE))


def list_holds(status: str | None = None, source: str | None = None, scope: str | None = None) -> QuerySet[PayoutHold]:
    """For the Admin queue (ADMN-F11)."""
    wanted = {"status": status, "source": source, "scope": scope}
    return PayoutHold.objects.filter(**{k: v for k, v in wanted.items() if v})


def _announce(event: str, hold: PayoutHold, distribution: Distribution | None, affected: Iterable[UUID]) -> None:
    distribution_id = str(distribution.pk) if distribution else None
    payload = {"hold_id": str(hold.pk), "distribution_id": distribution_id}
    events.emit(
        event, {**payload, "scope": hold.scope, "target_id": str(hold.target_id)}, dedupe_key=f"{event}:{hold.pk}"
    )
    founder_text, affected_text = _TEXT[event]
    path = f"/distributions/{distribution_id}" if distribution_id else "/settings/payouts"
    if distribution is not None:
        owner = distribution.startup.owner_id
        # One notice to the founder per distribution and source, not one per held investor.
        notify(
            owner,
            event,
            body=founder_text,
            payload=payload,
            path=path,
            dedupe_key=f"{event}:{distribution.pk}:{hold.source}:{owner}",
        )
    for user_id in affected:
        notify(
            user_id, event, body=affected_text, payload=payload, path=path, dedupe_key=f"{event}:{hold.pk}:{user_id}"
        )


def _affected(scope: str, target_id: UUID) -> list[UUID]:
    if scope == c.SCOPE_USER:
        return list(User.objects.filter(pk=target_id).values_list("pk", flat=True))
    if scope == c.SCOPE_RELEASE:
        from crowdraise.milestones.models import Release

        return list(Release.objects.filter(pk=target_id).values_list("contract__founder_id", flat=True))
    return []


@transaction.atomic
def create(
    *,
    scope: str,
    target_id: UUID,
    source: str,
    reason: str,
    reason_code: str = "",
    actor: User | None = None,
    dispute_id: UUID | None = None,
) -> PayoutHold:
    """Hold a payment; the existing active hold of the same source is returned unchanged."""
    if scope not in c.HOLD_SCOPES or source not in c.HOLD_SOURCES:
        raise ValueError(f"unknown hold scope or source: {scope}, {source}")
    distribution = allocation = None
    if scope == c.SCOPE_ALLOCATION:
        locked = lock_allocation(target_id)
        if locked is None:
            raise DomainError("not_found", "Not found.", 404)
        distribution, allocation = locked
        # A claimed allocation is being transferred, or may already have been: nothing can stop it now.
        if allocation.status not in (c.PENDING, c.HELD) or allocation.transfer_started_at:
            raise not_challengeable()
    existing = PayoutHold.objects.filter(scope=scope, target_id=target_id, source=source, status=c.HOLD_ACTIVE).first()
    if existing is not None:
        return existing
    hold = PayoutHold.objects.create(
        scope=scope,
        target_id=target_id,
        source=source,
        reason=reason,
        reason_code=reason_code,
        created_by=actor,
        dispute_id=dispute_id,
        original_amount_minor=allocation.amount_minor if allocation else None,
    )
    if allocation is not None and allocation.status != c.HELD:
        allocation.status = c.HELD
        allocation.save(update_fields=["status", "updated_at"])
    audit.record(
        actor=actor,
        action="payout_hold.created",
        target_type="payout_hold",
        target_id=hold.pk,
        data={"scope": scope, "target_id": str(target_id), "source": source},
        after={"status": c.HOLD_ACTIVE, "amount_minor": hold.original_amount_minor},
    )
    affected = [allocation.investor_id] if allocation else _affected(scope, target_id)
    _announce("payout.held", hold, distribution, affected)
    return hold


def _decision_reason(reason: str) -> str:
    text = (reason or "").strip()
    if not c.REASON_MIN <= len(text) <= c.REASON_MAX:
        raise _invalid("reason", f"{c.REASON_MIN} to {c.REASON_MAX} characters.")
    return text


def _lock(hold: PayoutHold) -> tuple[PayoutHold, Distribution | None, DistributionAllocation | None]:
    distribution = allocation = None
    if hold.scope == c.SCOPE_ALLOCATION:
        locked = lock_allocation(hold.target_id)
        assert locked is not None  # noqa: S101 - allocations are never deleted
        distribution, allocation = locked
    row = PayoutHold.objects.select_for_update().get(pk=hold.pk)
    if row.status != c.HOLD_ACTIVE:
        raise DomainError("hold_not_active", "This hold was already decided.", 409, {"status": row.status})
    return row, distribution, allocation


def _close(hold: PayoutHold, status: str, actor: User, reason: str) -> None:
    hold.status, hold.decided_by, hold.decided_at, hold.decision_reason = status, actor, timezone.now(), reason
    hold.save(
        update_fields=["status", "decided_by", "decided_at", "decision_reason", "corrected_amount_minor", "updated_at"]
    )


@transaction.atomic
def release(hold: PayoutHold, *, actor: User, reason: str) -> PayoutHold:
    text = _decision_reason(reason)
    hold, distribution, allocation = _lock(hold)
    _close(hold, c.HOLD_RELEASED, actor, text)
    if allocation is not None and allocation.status == c.HELD:
        if not active_for(hold.scope, hold.target_id):
            allocation.status = c.PENDING
            allocation.save(update_fields=["status", "updated_at"])
    audit.record(
        actor=actor,
        action="payout_hold.released",
        target_type="payout_hold",
        target_id=hold.pk,
        data={"target_id": str(hold.target_id)},
        reason=text,
        before={"status": c.HOLD_ACTIVE},
        after={"status": c.HOLD_RELEASED},
    )
    affected = [allocation.investor_id] if allocation else _affected(hold.scope, hold.target_id)
    _announce("payout.released", hold, distribution, affected)
    return hold


@transaction.atomic
def correct(hold: PayoutHold, *, amount_minor: int, actor: User, reason: str) -> PayoutHold:
    """Set the final amount of a held allocation (0 cancels it) and close all its holds."""
    text = _decision_reason(reason)
    if type(amount_minor) is not int or not 0 <= amount_minor <= c.MAX_AMOUNT_MINOR:
        raise _invalid("amount_minor", "A whole number of minor units, 0 or more.")
    hold, distribution, allocation = _lock(hold)
    if allocation is None or distribution is None:
        raise DomainError("correction_not_supported", "Only a distribution payment can be corrected.", 409)
    before = allocation.amount_minor
    if amount_minor != before and distribution.status == c.FUNDING and distribution.payment_started_at:
        raise DomainError("payment_processing", "The founder's payment is in progress. Try again when it ends.", 409)
    if distribution.status in FUNDED and amount_minor > before:
        raise DomainError("correction_exceeds_funded", "The founder has not paid that much.", 409)
    allocation.amount_minor = amount_minor
    allocation.status = c.PENDING if amount_minor else c.CANCELLED
    allocation.save(update_fields=["amount_minor", "status", "updated_at"])
    hold.corrected_amount_minor = amount_minor
    _close(hold, c.HOLD_CORRECTED, actor, text)
    for other in PayoutHold.objects.select_for_update().filter(
        scope=hold.scope, target_id=hold.target_id, status=c.HOLD_ACTIVE
    ):
        other.corrected_amount_minor = amount_minor
        _close(other, c.HOLD_CORRECTED, actor, text)
    if distribution.status not in FUNDED:
        if amount_minor != before:
            _recompute_total(distribution)
    elif amount_minor < before:
        funding.start_refund(distribution, allocation, hold, before - amount_minor)
    audit.record(
        actor=actor,
        action="payout_hold.corrected",
        target_type="payout_hold",
        target_id=hold.pk,
        data={"allocation_id": str(allocation.pk)},
        reason=text,
        before={"amount_minor": before},
        after={"amount_minor": amount_minor},
    )
    _announce("payout.corrected", hold, distribution, [allocation.investor_id])
    return hold


def _recompute_total(distribution: Distribution) -> None:
    """Before funding the total is the sum of the allocations; nothing left to pay cancels the distribution."""
    distribution.distributable_minor = int(distribution.allocations.aggregate(total=Sum("amount_minor"))["total"] or 0)
    approved = distribution.status in (c.APPROVED, c.FUNDING)
    if approved:
        funding.supersede(distribution)
    if not distribution.distributable_minor:
        distribution.status = c.CANCELLED
    elif approved:
        funding.ask_to_approve_again(distribution)
    distribution.save()
