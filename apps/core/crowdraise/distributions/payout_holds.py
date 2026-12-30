"""Payout holds (DIST-F04, FR14.1.13, A-26): a payout someone questions waits until an Admin decides.

    payout_holds.create(scope="distribution_allocation", target_id=…, source="investor_challenge", reason=…, actor=…)
    payout_holds.release(hold, actor=admin, reason=…)                     # pay it as it is
    payout_holds.correct(hold, amount_minor=40_000, actor=admin, reason=…)  # pay another amount, 0 or more
    payout_holds.active_for("user", user.id)                              # what other modules ask

One table serves every kind of payout (DIST-A9): MILE asks through a payout blocker, MKT will ask `active_for`, and
ADMN-F11 lists and decides. Lock order: distribution, allocation, hold.
"""

import logging
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold
from crowdraise.distributions.reports import admin_reason, invalid
from crowdraise.notifications import notify
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)


# --- reads -----------------------------------------------------------------------------------------------------------


def active_for(scope: str, target_id: UUID) -> list[PayoutHold]:
    return list(
        PayoutHold.objects.filter(scope=scope, target_id=target_id, status=c.HOLD_ACTIVE).order_by("created_at")
    )


def list_holds(status: str | None = None, source: str | None = None, scope: str | None = None) -> QuerySet[PayoutHold]:
    """Holds for the Admin queue (ADMN-F11), newest first."""
    chosen = {"status": status, "source": source, "scope": scope}
    return PayoutHold.objects.filter(**{k: v for k, v in chosen.items() if v}).order_by("-created_at", "-id")


def payout_blocker(user: User, release: Any) -> str | None:
    """MILE payout blocker: an active hold on the person, or on the release this payout belongs to."""
    held = bool(active_for(c.SCOPE_USER, user.pk)) or (
        release is not None and bool(active_for(c.SCOPE_RELEASE, release.pk))
    )
    return c.WAIT_PAYOUT_HOLD if held else None


# --- locking ---------------------------------------------------------------------------------------------------------


def locked_allocation(allocation_id: UUID) -> tuple[Distribution, DistributionAllocation]:
    """The allocation and its distribution, distribution first. Must run in a transaction."""
    distribution_id = (
        DistributionAllocation.objects.filter(pk=allocation_id).values_list("distribution_id", flat=True).first()
    )
    if distribution_id is None:
        raise DomainError("not_found", "Not found.", 404)
    distribution = Distribution.objects.select_for_update().get(pk=distribution_id)
    return distribution, DistributionAllocation.objects.select_for_update().get(pk=allocation_id)


def not_challengeable(status: str) -> DomainError:
    return DomainError(
        "allocation_not_challengeable", "This payment was already sent or closed.", 409, {"status": status}
    )


# --- creating --------------------------------------------------------------------------------------------------------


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
    """Hold a payout. Returns the active hold of the same source when there is one."""
    if scope not in c.SCOPES or source not in c.SOURCES:
        raise ValueError(f"unknown hold {scope!r}/{source!r}")
    with transaction.atomic():
        distribution: Distribution | None = None
        allocation: DistributionAllocation | None = None
        if scope == c.SCOPE_ALLOCATION:
            distribution, allocation = locked_allocation(target_id)
        existing = PayoutHold.objects.filter(
            scope=scope, target_id=target_id, source=source, status=c.HOLD_ACTIVE
        ).first()
        if existing is not None:
            if dispute_id is not None and existing.dispute_id is None:
                existing.dispute_id = dispute_id  # the contract was disputed first, now this payment is as well
                existing.save(update_fields=["dispute_id", "updated_at"])
            return existing
        if allocation is not None and allocation.status not in c.HOLDABLE:
            raise not_challengeable(allocation.status)
        try:
            with transaction.atomic():
                hold = PayoutHold.objects.create(
                    scope=scope,
                    target_id=target_id,
                    source=source,
                    reason=reason.strip(),
                    reason_code=reason_code[:200],
                    created_by=actor,
                    dispute_id=dispute_id,
                    original_amount_minor=allocation.amount_minor if allocation is not None else None,
                )
        except IntegrityError:
            return PayoutHold.objects.get(scope=scope, target_id=target_id, source=source, status=c.HOLD_ACTIVE)
        if allocation is not None and allocation.status != c.A_HELD:
            if allocation.status == c.A_FAILED:
                from crowdraise.funding import retries

                retries.cancel_open("transfer", allocation.pk)
            allocation.status, allocation.waiting_reason = c.A_HELD, ""
            allocation.save(update_fields=["status", "waiting_reason", "updated_at"])
        audit.record(
            actor=actor,
            action="payout.held",
            target_type="payout_hold",
            target_id=hold.pk,
            data={
                "scope": scope,
                "target_id": str(target_id),
                "source": source,
                "reason_code": hold.reason_code,
                "amount_minor": hold.original_amount_minor,
            },
        )
        events.emit("payout.held", _payload(hold, distribution), dedupe_key=f"payout.held:{hold.pk}")
        _tell_held(hold, distribution, allocation)
    logger.info("distributions.payout_held", extra={"hold_id": str(hold.pk), "scope": scope, "source": source})
    return hold


def _payload(hold: PayoutHold, distribution: Distribution | None) -> dict[str, Any]:
    return {
        "hold_id": str(hold.pk),
        "scope": hold.scope,
        "target_id": str(hold.target_id),
        "distribution_id": str(distribution.pk) if distribution is not None else None,
    }


def _owner_of(hold: PayoutHold) -> UUID | None:
    """The person paid by a payout outside this app (None when the module that owns it is not built)."""
    if hold.scope == c.SCOPE_USER:
        return hold.target_id
    if hold.scope == c.SCOPE_RELEASE:
        from crowdraise.milestones.models import Release

        return Release.objects.filter(pk=hold.target_id).values_list("contract__founder_id", flat=True).first()
    return None


def _tell(
    hold: PayoutHold, event_type: str, user_id: UUID, body: str, distribution: Distribution | None, key: str
) -> None:
    notify(
        user_id,
        event_type,
        body=body,
        payload=_payload(hold, distribution),
        path=f"/distributions/{distribution.pk}" if distribution is not None else "/settings/payouts",
        dedupe_key=key,
    )


def _tell_held(hold: PayoutHold, distribution: Distribution | None, allocation: DistributionAllocation | None) -> None:
    if distribution is None or allocation is None:
        owner = _owner_of(hold)
        if owner is not None:
            _tell(hold, "payout.held", owner, "A payout to you is under review.", None, f"payout.held:{hold.pk}")
        return
    _tell(
        hold,
        "payout.held",
        allocation.investor_id,
        "A distribution payment to you is under review. We will tell you when it is decided.",
        distribution,
        f"payout.held:{hold.pk}",
    )
    # A flagged report holds every payment at once: one message to the founder, not one per investor.
    whole = hold.source == c.SRC_FLAG
    _tell(
        hold,
        "payout.held",
        distribution.startup.owner_id,
        "Your distribution is under review because of its profit and loss report."
        if whole
        else "One payment of your distribution is under review. The other payments go on.",
        distribution,
        f"payout.held:{distribution.pk}:{hold.source}" if whole else f"payout.held:{hold.pk}",
    )


# --- deciding --------------------------------------------------------------------------------------------------------


def _locked(hold: PayoutHold) -> tuple[PayoutHold, Distribution | None, DistributionAllocation | None]:
    distribution = allocation = None
    if hold.scope == c.SCOPE_ALLOCATION:
        distribution, allocation = locked_allocation(hold.target_id)
    locked = PayoutHold.objects.select_for_update().get(pk=hold.pk)
    if locked.status != c.HOLD_ACTIVE:
        raise DomainError("hold_not_active", "This hold was already decided.", 409, {"status": locked.status})
    return locked, distribution, allocation


def _close(hold: PayoutHold, status: str, actor: User | None, reason: str, amount: int | None = None) -> None:
    hold.status, hold.decided_by, hold.decided_at, hold.decision_reason = status, actor, timezone.now(), reason
    hold.corrected_amount_minor = amount
    hold.save(
        update_fields=[
            "status",
            "decided_by",
            "decided_at",
            "decision_reason",
            "corrected_amount_minor",
            "updated_at",
        ]
    )


def _record(hold: PayoutHold, action: str, actor: User | None, reason: str, before: Any, after: Any) -> None:
    audit.record(
        actor=actor,
        action=action,
        target_type="payout_hold",
        target_id=hold.pk,
        data={"scope": hold.scope, "target_id": str(hold.target_id), "source": hold.source},
        before=before,
        after=after,
        reason=reason,
    )


def release(hold: PayoutHold, *, actor: User | None, reason: str) -> PayoutHold:
    """Let the payout go as it is. It is sent once no other hold is left (`payout.released` starts the next run)."""
    text = admin_reason(reason)
    with transaction.atomic():
        locked, distribution, allocation = _locked(hold)
        _close(locked, c.HOLD_RELEASED, actor, text)
        free = not active_for(locked.scope, locked.target_id)
        amount = allocation.amount_minor if allocation is not None else None
        if allocation is not None and free and allocation.status == c.A_HELD:
            allocation.status, allocation.attempts = c.A_PENDING, 0
            allocation.save(update_fields=["status", "attempts", "updated_at"])
        _record(
            locked,
            "payout.released",
            actor,
            text,
            {"status": c.HOLD_ACTIVE, "amount_minor": amount},
            {"status": c.HOLD_RELEASED, "amount_minor": amount},
        )
        events.emit("payout.released", _payload(locked, distribution), dedupe_key=f"payout.released:{locked.pk}")
        if free:
            person = allocation.investor_id if allocation is not None else _owner_of(locked)
            if person is not None:
                body = "The review of your payout is finished. It will be paid with the next run."
                _tell(locked, "payout.released", person, body, distribution, f"payout.released:{locked.pk}")
        if distribution is None:
            _resume_other(locked)
    logger.info("distributions.payout_released", extra={"hold_id": str(locked.pk), "scope": locked.scope})
    return locked


def _resume_other(hold: PayoutHold) -> None:
    owner = _owner_of(hold)
    if owner is not None:
        from crowdraise.milestones import releases

        releases.resume_founder(owner)


def correct(hold: PayoutHold, *, amount_minor: int, actor: User | None, reason: str) -> PayoutHold:
    """Give a held allocation its final amount (0 closes it). Closes every active hold on it, because the Admin has
    decided. Before the founder paid, the total changes and an approval is asked for again; after it, the amount can
    only go down and the difference goes back to the founder (F05)."""
    text = admin_reason(reason)
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or not 0 <= amount_minor <= c.AMOUNT_MAX:
        raise invalid("amount_minor", "Enter 0 or more, in cents.")
    if hold.scope != c.SCOPE_ALLOCATION:
        raise DomainError("hold_not_correctable", "Only a distribution payment can be corrected.", 409)
    from crowdraise.distributions import funding, refunds, services

    with transaction.atomic():
        locked, distribution, allocation = _locked(hold)
        assert distribution is not None and allocation is not None  # noqa: S101 - the scope was checked
        if allocation.status not in c.HOLDABLE:
            raise not_challengeable(allocation.status)
        if allocation.transfer_started_at is not None or funding.is_processing(distribution):
            raise DomainError("payment_processing", "A payment is being processed. Try again when it is done.", 409)
        before = allocation.amount_minor
        funded = distribution.status in c.FUNDED
        if funded and amount_minor > before:
            raise DomainError(
                "correction_exceeds_funded",
                "The founder already paid, so the amount can only go down.",
                409,
                {"funded_minor": before},
            )
        allocation.amount_minor = amount_minor
        allocation.status = c.A_PENDING if amount_minor else c.A_CANCELLED
        allocation.attempts, allocation.waiting_reason = 0, ""
        allocation.save(update_fields=["amount_minor", "status", "attempts", "waiting_reason", "updated_at"])
        for other in PayoutHold.objects.select_for_update().filter(
            scope=locked.scope, target_id=locked.target_id, status=c.HOLD_ACTIVE
        ):
            _close(other, c.HOLD_CORRECTED, actor, text, amount_minor)
        locked.refresh_from_db()
        services.refresh_total(distribution)
        if funded:
            if amount_minor < before:
                refunds.create(distribution, allocation, locked, before - amount_minor)
        else:
            funding.reopen_after_correction(distribution)
        _record(
            locked,
            "payout.corrected",
            actor,
            text,
            {"amount_minor": before},
            {"amount_minor": amount_minor},
        )
        events.emit("payout.corrected", _payload(locked, distribution), dedupe_key=f"payout.corrected:{locked.pk}")
        was, now = money.format(before, distribution.currency), money.format(amount_minor, distribution.currency)
        for user_id, body in (
            (allocation.investor_id, f"After a review, your distribution payment changed from {was} to {now}."),
            (distribution.startup.owner_id, f"After a review, one payment changed from {was} to {now}."),
        ):
            _tell(locked, "payout.corrected", user_id, body, distribution, f"payout.corrected:{locked.pk}:{user_id}")
    logger.info("distributions.payout_corrected", extra={"hold_id": str(locked.pk)})
    return locked
