"""An investor's challenge and the `payout` dispute subject (DIST-F04, module rule 11). Both hold one allocation."""

from datetime import datetime, timedelta
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from crowdraise.accounts.models import User
from crowdraise.disputes.models import CLOSED, Dispute
from crowdraise.disputes.registry import SubjectContext
from crowdraise.distributions import constants as c
from crowdraise.distributions import payout_holds
from crowdraise.distributions.access import not_found, parse_id
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold
from crowdraise.platform import settings as platform_settings
from crowdraise.platform.errors import DomainError

CHALLENGE_REASON_MIN = 20


def window_ends(distribution: Distribution) -> datetime:
    return distribution.created_at + timedelta(days=platform_settings.get("dispute_window_days"))


def _own(user: User, allocation_id: UUID) -> tuple[Distribution, DistributionAllocation] | None:
    """The investor's own allocation, locked."""
    if not DistributionAllocation.objects.filter(pk=allocation_id, investor=user).exists():
        return None
    return payout_holds.lock_allocation(allocation_id)


@transaction.atomic
def challenge(user: User, distribution_id: str, allocation_id: str, reason: str) -> DistributionAllocation:
    pk = parse_id(allocation_id)
    found = _own(user, pk)
    if found is None or found[0].pk != parse_id(distribution_id):
        raise not_found()
    distribution, allocation = found
    if timezone.now() > window_ends(distribution):
        raise DomainError("challenge_window_closed", "The time to challenge this payment has passed.", 409)
    if allocation.status not in (c.PENDING, c.HELD):
        raise payout_holds.not_challengeable()
    if PayoutHold.objects.filter(
        scope=c.SCOPE_ALLOCATION, target_id=pk, source=c.SOURCE_CHALLENGE, status=c.HOLD_ACTIVE
    ).exists():
        raise DomainError("already_challenged", "You already challenged this payment.", 409)
    payout_holds.create(scope=c.SCOPE_ALLOCATION, target_id=pk, source=c.SOURCE_CHALLENGE, reason=reason, actor=user)
    allocation.refresh_from_db()
    return allocation


# --- the CNTR dispute subject `payout` ----------------------------------------------------------------------------


def resolve(subject_id: UUID, user: User) -> SubjectContext | None:
    found = _own(user, subject_id)
    if found is None:
        return None
    distribution, allocation = found
    if allocation.status not in (c.PENDING, c.HELD):
        raise payout_holds.not_challengeable()
    # CNTR only looks for duplicates of disputes that freeze a contract, so this subject checks its own.
    open_one = Dispute.objects.filter(subject_type="payout", subject_id=subject_id).exclude(status__in=CLOSED).first()
    if open_one is not None:
        raise DomainError("dispute_already_open", "A dispute is already open.", 409, {"dispute_id": str(open_one.pk)})
    ends = window_ends(distribution)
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


def freeze(dispute: Dispute) -> None:
    payout_holds.create(
        scope=c.SCOPE_ALLOCATION,
        target_id=dispute.subject_id,
        source=c.SOURCE_DISPUTE,
        reason="An investor disputed this payment.",
        actor=dispute.raised_by,
        dispute_id=dispute.pk,
    )
