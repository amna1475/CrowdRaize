"""Payout accounts (founders and investors) and bank payouts (MILE-F04/F05, DIST-F06, spec §8 M8.3).

Onboarding happens on the provider's hosted pages; the provider verifies the bank account. CrowdRaise stores only
the bank's last four digits and the provider's references. `sync` is shared by the onboarding endpoint and the
`account.updated` webhook: the fake has no hosted page, so syncing right after creation makes the demo account
active at once, while the real provider activates it later through the webhook.
"""

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import events, ledger
from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.audit import services as audit
from crowdraise.milestones import constants as c
from crowdraise.milestones.models import Payout, PayoutAccount, Release
from crowdraise.notifications import notify
from crowdraise.onboarding.eligibility import assert_financial_eligible
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.services import provider
from crowdraise.payments.types import ConnectedAccount, ProviderEvent
from crowdraise.payments.webhooks import HandlerResult
from crowdraise.platform import providers
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)


def _provider_name() -> str:
    return "stripe" if providers.modes().get("payments") == "real" else "fake"


def _settings_url(result: str) -> str:
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}{c.PAYOUT_SETTINGS_PATH}?result={result}"


def _status_for(connected: ConnectedAccount) -> str:
    if connected.payouts_enabled and connected.details_submitted:
        return c.PAYOUT_ACTIVE
    if connected.details_submitted:
        return c.PAYOUT_RESTRICTED
    return c.PAYOUT_PENDING


def _last4(value: str | None) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits[-4:]


def _account_kind(user: User) -> str:
    return "investor" if user.role == Role.INVESTOR else c.PAYOUT_ACCOUNT_KIND


def start_onboarding(user: User) -> str:
    """Create (once) the user's connected account and return the provider's hosted onboarding link."""
    if user.role not in (Role.FOUNDER, Role.INVESTOR):
        raise DomainError("forbidden_role", "Only founders and investors can set up a payout account.", 403)
    assert_financial_eligible(user)
    account = PayoutAccount.objects.filter(user=user).first()
    if account is None:
        # The idempotency key makes a retried or concurrent call return the same provider account.
        connected = provider().create_connected_account(
            owner_ref=f"user:{user.pk}", kind=_account_kind(user), idempotency_key=f"payout-account:{user.pk}"
        )
        with transaction.atomic():
            account, created = PayoutAccount.objects.get_or_create(
                user=user, defaults={"provider": _provider_name(), "provider_account_id": connected.id}
            )
        if created:
            logger.info("payout_account.created", extra={"payout_account_id": str(account.pk)})
    link = provider().create_account_link(
        connected_account_id=account.provider_account_id,
        return_url=_settings_url("return"),
        refresh_url=_settings_url("refresh"),
    )
    with transaction.atomic():
        PayoutAccount.objects.filter(pk=account.pk).update(last_link_at=timezone.now(), updated_at=timezone.now())
        audit.record(
            actor=user,
            action="payout_account.onboarding_started",
            target_type="payout_account",
            target_id=account.pk,
            data={"payout_account_id": str(account.pk)},
        )
    sync(account)
    return link


def sync(account: PayoutAccount, connected: ConnectedAccount | None = None) -> PayoutAccount:
    """Bring the row in line with the provider's account (read now, or the webhook's snapshot)."""
    if connected is None:
        connected = provider().get_connected_account(account.provider_account_id)
    with transaction.atomic():
        row = PayoutAccount.objects.select_for_update().get(pk=account.pk)
        now = timezone.now()
        before_status, old_ref = row.status, row.external_account_ref
        new_status = _status_for(connected)
        new_ref = str(connected.external_account_id or "")[:100] or old_ref
        row.status = new_status
        row.bank_last4 = _last4(connected.bank_last4) or row.bank_last4
        row.external_account_ref = new_ref
        row.last_synced_at = now
        if new_status == c.PAYOUT_ACTIVE and row.onboarded_at is None:
            row.onboarded_at = now
        row.save(
            update_fields=[
                "status",
                "bank_last4",
                "external_account_ref",
                "last_synced_at",
                "onboarded_at",
                "updated_at",
            ]
        )
        if before_status != new_status:
            audit.record(
                actor=None,
                action="payout_account.status_changed",
                target_type="payout_account",
                target_id=row.pk,
                data={"payout_account_id": str(row.pk), "user_id": str(row.user_id)},
                before={"status": before_status},
                after={"status": new_status},
            )
            if new_status == c.PAYOUT_ACTIVE:
                # F05 resumes payouts waiting for an active account.
                events.emit(
                    "payout_account.activated",
                    {"user_id": str(row.user_id)},
                    dedupe_key=f"payout_account.activated:{row.pk}:{now.isoformat()}",
                )
        if old_ref and new_ref != old_ref:
            # F11 starts the bank-change hold from this; provider references only, never bank numbers.
            events.emit(
                "payout_account.bank_changed",
                {
                    "user_id": str(row.user_id),
                    "payout_account_id": str(row.pk),
                    "old_ref": old_ref,
                    "new_ref": new_ref,
                },
                dedupe_key=f"payout_account.bank_changed:{row.pk}:{new_ref}",
            )
    if before_status != new_status:
        logger.info(
            "payout_account.status_changed",
            extra={"payout_account_id": str(row.pk), "before": before_status, "after": new_status},
        )
    return row


def _snapshot(data: dict[str, Any], account_id: str) -> ConnectedAccount:
    bank_last4 = data.get("bank_last4")
    external = data.get("external_account_id")
    return ConnectedAccount(
        id=account_id,
        kind=str(data.get("kind") or c.PAYOUT_ACCOUNT_KIND),
        payouts_enabled=bool(data.get("payouts_enabled")),
        details_submitted=bool(data.get("details_submitted")),
        bank_last4=str(bank_last4) if bank_last4 else None,
        external_account_id=str(external) if external else None,
    )


def handle_account_event(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    """`account.*` webhooks (MILE-A10): `account.updated` of a known payout account re-syncs it."""
    account_id = str(event.data.get("connected_account_id") or "")
    if event.type != "account.updated" or not account_id:
        return HandlerResult("ignored", False)
    account = PayoutAccount.objects.filter(provider_account_id=account_id).first()
    if account is None:
        return HandlerResult("ignored", False, unmatched_reason="unknown_connected_account")
    sync(account, _snapshot(event.data, account_id))
    return HandlerResult("account_synced", True)


# --- MILE-F05: payouts ------------------------------------------------------------------------------------------------

# F10 adds `release_dispute_open`, F11 `payout_account_change_hold` (MILE-A8): fn(founder, release) -> reason or None.
PayoutBlocker = Callable[[User, Release | None], str | None]
_payout_blockers: list[PayoutBlocker] = []


def register_blocker(fn: PayoutBlocker) -> None:
    if fn not in _payout_blockers:
        _payout_blockers.append(fn)


def blockers(founder: User, release: Release | None) -> list[str]:
    """Why this founder's payout must wait now (empty: it can go). Order: built-in reasons, then registered ones."""
    reasons = []
    if not PayoutAccount.objects.filter(user_id=founder.pk, status=c.PAYOUT_ACTIVE).exists():
        reasons.append(c.WAIT_NO_ACTIVE_PAYOUT_ACCOUNT)
    if founder.status == UserStatus.SUSPENDED:
        reasons.append(c.WAIT_FOUNDER_SUSPENDED if founder.role == Role.FOUNDER else c.WAIT_ACCOUNT_SUSPENDED)
    for fn in _payout_blockers:
        reason = fn(founder, release)
        if reason:
            reasons.append(reason)
    return reasons


def ensure_for_release(release: Release) -> Payout | None:
    """The release's payout row (created once, key `payout:<release id>`); None when nothing is left after the fee."""
    if release.net_minor <= 0:
        return None
    payout, _ = Payout.objects.get_or_create(
        release=release,
        defaults={
            "recipient_id": release.contract.founder_id,
            "amount_minor": release.net_minor,
            "currency": release.currency,
            "idempotency_key": f"payout:{release.pk}",
        },
    )
    return payout


def ensure_for_source(
    source: str, source_id: UUID, recipient_id: UUID, amount_minor: int, currency: str, key: str
) -> Payout:
    """The bank payout of money already transferred from the platform (DIST-A18), created once per source."""
    payout, _ = Payout.objects.get_or_create(
        source=source,
        source_id=source_id,
        defaults={
            "recipient_id": recipient_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "idempotency_key": key,
        },
    )
    return payout


def enqueue_send(payout_id: UUID, *, countdown: int | None = None) -> None:
    from crowdraise.milestones.tasks import send_payout_task

    def go() -> None:
        if countdown:
            send_payout_task.apply_async(args=(str(payout_id),), countdown=countdown)
        else:
            send_payout_task.delay(str(payout_id))

    transaction.on_commit(go)


def _call_create(payout: Payout, connected_account_id: str) -> tuple[bool, str, str, bool]:
    """One `create_payout`. Returns `(accepted, ref, error_code, definite)` (see `releases._call`)."""
    try:
        result = provider().create_payout(
            connected_account_id=connected_account_id,
            amount_minor=payout.amount_minor,
            currency=payout.currency,
            idempotency_key=payout.provider_key,
        )
    except ProviderUnavailable:
        return False, "", "provider_unavailable", False
    except ProviderError as exc:
        return False, "", (str(exc) or "provider_error")[:50], False
    except DomainError as exc:
        return False, "", exc.code[:50], True
    if result.status in ("pending", "paid"):
        return True, result.id, "", True
    return False, result.id, (result.failure_code or "failed")[:50], True


def send(payout_id: UUID, *, automatic: bool = True) -> bool:
    """Send a payout unless a blocker applies (module rule 4). `automatic=False` is an Admin-confirmed attempt. True
    when the provider accepted it (or did before)."""
    payout = Payout.objects.select_related("recipient", "release").filter(pk=payout_id).first()
    if payout is None:
        return False
    if payout.status in (c.PAYOUT_SENT, c.PAYOUT_PAID):
        return True
    if payout.status == c.PAYOUT_FAILED and automatic:
        with transaction.atomic():
            _ask_admin(payout)  # the request may have been lost
        return False
    if payout.status not in (c.PAYOUT_PENDING, c.PAYOUT_FAILED):
        return False
    reasons = blockers(payout.recipient, payout.release)
    if reasons:
        with transaction.atomic():
            locked = Payout.objects.select_for_update().get(pk=payout.pk)
            if locked.status in (c.PAYOUT_PENDING, c.PAYOUT_FAILED) and locked.waiting_reason != reasons[0]:
                locked.waiting_reason = reasons[0]
                locked.save(update_fields=["waiting_reason", "updated_at"])
        logger.info("milestones.payout_waiting", extra={"payout_id": str(payout.pk), "reason": reasons[0]})
        return False
    account = PayoutAccount.objects.get(user_id=payout.recipient_id)
    ok, ref, code, definite = _call_create(payout, account.provider_account_id)
    with transaction.atomic():
        locked = Payout.objects.select_for_update(of=("self",)).select_related("release").get(pk=payout.pk)
        if locked.status in (c.PAYOUT_SENT, c.PAYOUT_PAID):
            return True
        if not ok:
            _failed(locked, code, definite=definite, automatic=automatic)
            return False
        now = timezone.now()
        if locked.sent_at is None:
            # the first send: a later bank refusal (`payout.failed`) gets its own automatic retry. A resend after a
            # refusal keeps its count, so a second refusal stops at `failed` with an Admin request (MILE-T38).
            locked.attempts = 0
        locked.status = c.PAYOUT_SENT
        locked.provider_ref = ref
        locked.sent_at = now
        locked.waiting_reason = ""
        locked.last_error = ""
        locked.save(
            update_fields=[
                "status",
                "provider_ref",
                "sent_at",
                "waiting_reason",
                "last_error",
                "attempts",
                "updated_at",
            ]
        )
        _retries().cancel_open(c.RETRY_KIND, locked.pk)
        _announce_sent(locked)
    logger.info("milestones.payout_sent", extra={"payout_id": str(payout.pk)})
    return True


def _retries() -> Any:
    from crowdraise.funding import retries

    return retries


def _contract_id(payout: Payout) -> str | None:
    return str(payout.release.contract_id) if payout.release is not None else None


def _announce_sent(payout: Payout) -> None:
    payload = {"payout_id": str(payout.pk), "contract_id": _contract_id(payout), "amount_minor": payout.amount_minor}
    audit.record(
        actor=None,
        action="payout.sent",
        target_type="payout",
        target_id=payout.pk,
        data={"payout_id": str(payout.pk), "amount_minor": payout.amount_minor, "provider_ref": payout.provider_ref},
    )
    events.emit("payout.sent", payload, dedupe_key=f"payout.sent:{payout.pk}")
    notify(
        payout.recipient_id,
        "payout.sent",
        body=f"A payout of {_usd(payout.amount_minor)} is on its way to your bank account.",
        payload=payload,
        path=c.PAYOUT_SETTINGS_PATH,
        dedupe_key=f"payout.sent:{payout.pk}",
    )


def _failed(payout: Payout, code: str, *, definite: bool, automatic: bool) -> None:
    """Record a failed attempt: one automatic retry after the delay, then `failed` and an Admin request."""
    payout.attempts += 1
    payout.last_error = code[:200]
    fields = ["attempts", "last_error", "status", "updated_at"]
    if definite:
        payout.key_version += 1
        fields.append("key_version")
    if automatic and payout.attempts < c.AUTO_ATTEMPTS:
        payout.status = c.PAYOUT_PENDING
        payout.save(update_fields=fields)
        enqueue_send(payout.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
    else:
        payout.status = c.PAYOUT_FAILED
        payout.save(update_fields=fields)
        if automatic:
            _ask_admin(payout)
            _announce_failed(payout)
    logger.warning(
        "milestones.payout_failed",
        extra={"payout_id": str(payout.pk), "error": code, "attempts": payout.attempts, "automatic": automatic},
    )


def retry_amount(payout_id: UUID) -> tuple[int, str] | None:
    return Payout.objects.filter(pk=payout_id).values_list("amount_minor", "currency").first()


def _ask_admin(payout: Payout) -> None:
    _retries().request_retry(
        c.RETRY_KIND,
        c.REF_PAYOUT,
        payout.pk,
        contract_id=payout.release.contract_id if payout.release is not None else None,
        error=payout.last_error or "failed",
    )


def _announce_failed(payout: Payout) -> None:
    from crowdraise.funding import alerts

    payload = {"payout_id": str(payout.pk), "contract_id": _contract_id(payout), "amount_minor": payout.amount_minor}
    events.emit("payout.failed", {**payload, "error": payout.last_error}, dedupe_key=f"payout.failed:{payout.pk}")
    notify(
        payout.recipient_id,
        "payout.failed",
        body=f"Your payout of {_usd(payout.amount_minor)} could not be sent. CrowdRaise is looking into it; check "
        "your payout account in the meantime.",
        payload=payload,
        path=c.PAYOUT_SETTINGS_PATH,
        dedupe_key=f"payout.failed:{payout.pk}:{payout.attempts}",
    )
    alerts.notify_admins(
        "payout.failed",
        body=f"A payout of {_usd(payout.amount_minor)} failed twice ({payout.last_error}) and needs confirmation.",
        payload=payload,
        area=c.PAYOUTS_ADMIN_AREA,
        path="/admin/monitoring/money-retries",
        dedupe_key=f"payout.failed:{payout.pk}:{payout.attempts}",
    )


def _usd(minor: int) -> str:
    return f"${minor / 100:,.2f}"


def handle_payout_event(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    """`payout.*` webhooks (MILE-A10): `payout.paid` posts the payout entry; `payout.failed` after `sent` retries once
    automatically, then asks an Admin. Unknown payouts are ignored."""
    ref = str(event.data.get("payout_id") or "")
    payout = Payout.objects.filter(provider_ref=ref).first() if ref else None
    if payout is None:
        return HandlerResult("ignored", False, unmatched_reason="unknown_payout")
    locked = Payout.objects.select_for_update(of=("self",)).select_related("release").get(pk=payout.pk)
    contract_id = locked.release.contract_id if locked.release is not None else None
    if event.type == "payout.paid":
        if locked.status != c.PAYOUT_SENT:
            return HandlerResult("ignored", False, unmatched_reason=f"payout_{locked.status}", contract_id=contract_id)
        entry = None
        if locked.source == c.SOURCE_RELEASE:  # other sources closed in the ledger at the transfer
            entry = ledger.post(
                "payout",
                ("payout", locked.pk),
                [
                    (
                        ledger.account("founder_payable", ("user", locked.recipient_id), locked.currency),
                        -locked.amount_minor,
                    ),
                    (ledger.account("provider_clearing", ("platform", None), locked.currency), locked.amount_minor),
                ],
                f"payout:{locked.pk}",
                contract_id=contract_id,
                memo="Payout to the founder's bank",
            )
        locked.status = c.PAYOUT_PAID
        locked.paid_at = timezone.now()
        locked.journal_entry = entry
        locked.save(update_fields=["status", "paid_at", "journal_entry", "updated_at"])
        if locked.release is not None and locked.release.status == c.RELEASE_TRANSFERRED:
            locked.release.status = c.RELEASE_PAID_OUT
            locked.release.save(update_fields=["status", "updated_at"])
        audit.record(
            actor=None,
            action="payout.paid",
            target_type="payout",
            target_id=locked.pk,
            data={"payout_id": str(locked.pk), "amount_minor": locked.amount_minor},
        )
        events.emit(
            "payout.paid",
            {"payout_id": str(locked.pk), "contract_id": str(contract_id) if contract_id else None},
            dedupe_key=f"payout.paid:{locked.pk}",
        )
        return HandlerResult("payout_paid", True, contract_id=contract_id, entry=entry)
    if event.type == "payout.failed":
        if locked.status != c.PAYOUT_SENT:
            return HandlerResult("ignored", False, unmatched_reason=f"payout_{locked.status}", contract_id=contract_id)
        _failed(locked, str(event.data.get("failure_code") or "failed"), definite=True, automatic=True)
        return HandlerResult("payout_failed", True, contract_id=contract_id)
    return HandlerResult("ignored", False, contract_id=contract_id)
