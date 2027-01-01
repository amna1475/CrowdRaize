"""Payout account changes and the release hold (MILE-F11, spec §8 M8.3, module rule 11, MILE-A9).

Only the provider sees bank details, so a change is detected from its `account.updated` webhook (F04 emits
`payout_account.bank_changed`). Each change is recorded once per new provider reference; releases and payouts to
that founder then wait `payout_change_hold_hours` (a release blocker and a payout blocker named
`payout_account_change_hold`), the investors on the founder's committed contracts are told without bank details, and
the 15-minute sweep lets the money go once the hold is over. Contracts stay as they are: the hold is about one
founder's money, not a contract's state.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from crowdraise.accounts.models import Role, User
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.milestones import constants as c
from crowdraise.milestones.models import PayoutAccount, PayoutAccountChange, Release
from crowdraise.notifications import notify
from crowdraise.platform import settings_service

logger = logging.getLogger(__name__)


def _hold_hours() -> int:
    return int(settings_service.get(c.HOLD_SETTING))


def _utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _source(account: PayoutAccount, now: datetime) -> str:
    recent = account.last_link_at is not None and now - account.last_link_at <= timedelta(
        minutes=c.FOUNDER_EDIT_WINDOW_MINUTES
    )
    return c.CHANGE_SOURCE_FOUNDER if recent else c.CHANGE_SOURCE_PROVIDER


def record_change(
    user_id: UUID, payout_account_id: UUID, old_ref: str, new_ref: str, *, source: str | None = None
) -> PayoutAccountChange:
    """Record a bank account change (once per account and new reference), start the hold and tell the investors."""
    existing = PayoutAccountChange.objects.filter(payout_account_id=payout_account_id, new_account_ref=new_ref).first()
    if existing is not None:
        return existing
    now = timezone.now()
    hours = _hold_hours()
    try:
        with transaction.atomic():
            account = PayoutAccount.objects.select_for_update().get(pk=payout_account_id)
            founder = User.objects.get(pk=user_id)
            change = PayoutAccountChange.objects.create(
                user=founder,
                payout_account=account,
                old_account_ref=old_ref[:100],
                new_account_ref=new_ref[:100],
                changed_at=now,
                release_hold_until=now + timedelta(hours=hours),
                source=source or _source(account, now),
                released_notified_at=None if hours else now,
            )
            hold_until = active_hold_until(founder.pk, now=now)
            change.notified_investors = _tell_investors(change, founder, hold_until)
            change.save(update_fields=["notified_investors", "updated_at"])
            if hold_until is not None:
                notify(
                    founder.pk,
                    "payout.held",
                    body=f"Payouts are held for {hours} hours after a bank account change, until {_utc(hold_until)}.",
                    payload={"change_id": str(change.pk), "hold_until": hold_until.isoformat()},
                    path=c.PAYOUT_SETTINGS_PATH,
                    dedupe_key=f"payout.held:{change.pk}",
                )
            audit.record(
                actor=None,
                action="payout_account.changed",
                target_type="payout_account",
                target_id=account.pk,
                data={
                    "change_id": str(change.pk),
                    "payout_account_id": str(account.pk),
                    "hold_until": hold_until.isoformat() if hold_until else None,
                },
            )
    except IntegrityError:
        raced = PayoutAccountChange.objects.filter(payout_account_id=payout_account_id, new_account_ref=new_ref).first()
        if raced is None:
            raise
        return raced
    logger.warning(
        "milestones.payout_account_changed",
        extra={"change_id": str(change.pk), "source": change.source, "hold_hours": hours},
    )
    return change


def _tell_investors(change: PayoutAccountChange, founder: User, hold_until: datetime | None) -> list[str]:
    if founder.role == Role.INVESTOR:  # DIST-F06: an investor's own bank change concerns only that investor
        notify(
            founder.pk,
            "payout_account.changed",
            body="Your payout bank account was changed. Contact support if you did not expect this.",
            payload={"change_id": str(change.pk), "hold_until": hold_until.isoformat() if hold_until else None},
            path=c.PAYOUT_SETTINGS_PATH,
            dedupe_key=f"payout_account.changed:{change.pk}:{founder.pk}",
        )
        return []
    contracts = Contract.objects.filter(founder=founder, status__in=cc.COMMITTED).select_related("startup")
    told: dict[UUID, str] = {}
    for contract in contracts.order_by("created_at"):
        if contract.investor_id in told:
            continue
        name = contract.startup.name
        held = (
            f"Releases to them are held until {_utc(hold_until)}." if hold_until else "Releases to them are not held."
        )
        notify(
            contract.investor_id,
            "payout_account.changed",
            body=f"The founder of {name} changed the bank account for payouts. {held} "
            "Contact support if you did not expect this.",
            payload={
                "change_id": str(change.pk),
                "contract_id": str(contract.pk),
                "hold_until": hold_until.isoformat() if hold_until else None,
            },
            path=f"/contracts/{contract.pk}",
            dedupe_key=f"payout_account.changed:{change.pk}:{contract.investor_id}",
        )
        told[contract.investor_id] = str(contract.investor_id)
    return list(told.values())


def active_hold_until(user_id: UUID, *, now: datetime | None = None) -> datetime | None:
    """End of the founder's current hold (the latest change wins), or None. One indexed query."""
    now = now or timezone.now()
    until = PayoutAccountChange.objects.filter(user_id=user_id, release_hold_until__gt=now).aggregate(
        until=Max("release_hold_until")
    )["until"]
    return until  # type: ignore[no-any-return]


def release_blocker(release: Release, contract: Contract) -> str | None:
    """F05 release blocker: a release to a founder under a hold stays `pending` (nothing posted)."""
    return c.WAIT_PAYOUT_ACCOUNT_CHANGE_HOLD if active_hold_until(contract.founder_id) else None


def payout_blocker(founder: User, release: Any) -> str | None:
    """F05 payout blocker: no payout to a founder under a hold."""
    return c.WAIT_PAYOUT_ACCOUNT_CHANGE_HOLD if active_hold_until(founder.pk) else None


def notify_ended(now: datetime | None = None) -> int:
    """Tell each founder once per change that their hold is over (run by the 15-minute sweep before it posts)."""
    now = now or timezone.now()
    ended = 0
    due = PayoutAccountChange.objects.filter(released_notified_at__isnull=True, release_hold_until__lte=now)
    for change_id, user_id in due.values_list("pk", "user_id"):
        if active_hold_until(user_id, now=now):
            continue  # a later change still holds this founder's money
        with transaction.atomic():
            change = PayoutAccountChange.objects.select_for_update().get(pk=change_id)
            if change.released_notified_at is not None:
                continue
            change.released_notified_at = now
            change.save(update_fields=["released_notified_at", "updated_at"])
            notify(
                user_id,
                "payout.released",
                body="The hold after your bank account change is over. Your releases and payouts go ahead now.",
                payload={"change_id": str(change.pk)},
                path=c.PAYOUT_SETTINGS_PATH,
                dedupe_key=f"payout.released:{change.pk}",
            )
            ended += 1
    return ended
