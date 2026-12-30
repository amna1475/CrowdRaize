"""How an investor questions a payment (DIST-F04, DIST-A11): a quick challenge, which only holds the payment until an
Admin has looked, or a formal dispute through CNTR's one raise path (`disputes.raise_`, subject `payout`)."""

from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from crowdraise.accounts.models import User
from crowdraise.disputes.models import CLOSED, Dispute
from crowdraise.disputes.registry import SubjectContext
from crowdraise.distributions import constants as c
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold
from crowdraise.distributions.reports import checked_reason, not_found
from crowdraise.platform import settings_service
from crowdraise.platform.errors import DomainError


def window_ends_at(distribution: Distribution) -> datetime:
    return distribution.created_at + timedelta(days=int(settings_service.get(c.WINDOW_SETTING)))


def _open_status(allocation: DistributionAllocation) -> bool:
    """Still possible to stop: not sent, not closed and not on its way right now."""
    return allocation.status in (c.A_PENDING, c.A_HELD) and allocation.transfer_started_at is None


def can_challenge(distribution: Distribution, allocation: DistributionAllocation, holds: list[PayoutHold]) -> bool:
    return (
        _open_status(allocation)
        and timezone.now() <= window_ends_at(distribution)
        and not any(hold.source == c.SRC_CHALLENGE for hold in holds)
    )


def challenge(user: User, distribution_id: UUID, allocation_id: UUID, *, reason: str) -> PayoutHold:
    """Hold the investor's own payment until an Admin decides; everyone else is still paid on time."""
    own = DistributionAllocation.objects.filter(pk=allocation_id, distribution_id=distribution_id, investor=user)
    if not own.exists():
        raise not_found()
    text = checked_reason(reason, low=c.CHALLENGE_MIN, high=c.CHALLENGE_MAX)
    with transaction.atomic():
        distribution, allocation = payout_holds.locked_allocation(allocation_id)
        if not _open_status(allocation):
            raise payout_holds.not_challengeable(allocation.status)
        ends = window_ends_at(distribution)
        if timezone.now() > ends:
            raise DomainError(
                "challenge_window_closed",
                "The time to question this payment is over.",
                409,
                {"window_ends_at": ends.isoformat()},
            )
        if any(h.source == c.SRC_CHALLENGE for h in payout_holds.active_for(c.SCOPE_ALLOCATION, allocation.pk)):
            raise DomainError("already_challenged", "You already questioned this payment.", 409)
        return payout_holds.create(
            scope=c.SCOPE_ALLOCATION,
            target_id=allocation.pk,
            source=c.SRC_CHALLENGE,
            reason=text,
            actor=user,
        )


# --- dispute subject `payout` ----------------------------------------------------------------------------------------


def resolve_payout(subject_id: UUID, user: User) -> SubjectContext | None:
    """Only the allocation's investor may dispute it. Runs inside `disputes.raise_`'s transaction."""
    if not DistributionAllocation.objects.filter(pk=subject_id, investor=user).exists():
        return None
    distribution, allocation = payout_holds.locked_allocation(subject_id)
    if not _open_status(allocation):
        raise payout_holds.not_challengeable(allocation.status)
    current = (
        Dispute.objects.filter(subject_type=c.SUBJECT_PAYOUT, subject_id=subject_id).exclude(status__in=CLOSED).first()
    )
    if current is not None:
        raise DomainError("dispute_already_open", "A dispute is already open.", 409, {"dispute_id": str(current.pk)})
    ends = window_ends_at(distribution)
    return SubjectContext(
        contract=allocation.contract,
        purchase_id=None,
        other_party_id=distribution.startup.owner_id,
        frozen_amount_minor=allocation.amount_minor,
        currency=distribution.currency,
        window_open=timezone.now() <= ends,
        window_ends_at=ends,
        freezes_contract=False,
    )


def freeze_payout(dispute: Dispute) -> None:
    payout_holds.create(
        scope=c.SCOPE_ALLOCATION,
        target_id=dispute.subject_id,
        source=c.SRC_DISPUTE,
        reason=dispute.reason,
        actor=dispute.raised_by,
        dispute_id=dispute.pk,
    )
