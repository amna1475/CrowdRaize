"""The founder approves a distribution and pays it in (DIST-F05, spec §8 M8.7).

`approve` freezes the amounts and asks the processor for one ACH payment of the total plus the processing cost
(DIST-A24). Only the verified `payment_request.succeeded` webhook counts the money: it posts one `distribution_in`
entry per allocation (DIST-A14) and one for the cost, and moves the distribution to `executing`.

Provider calls run outside transactions under the key `dist-fund:{distribution}:{attempt}`. A new request (expired,
failed, corrected or returned payment) uses the next attempt; a payment on an older request is unmatched money.
"""

import logging
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import events, ledger, payments
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import constants as c
from crowdraise.distributions import payout_holds, services
from crowdraise.distributions.models import Distribution
from crowdraise.funding import alerts, gate
from crowdraise.funding.constants import DEFAULT_RETURN_TEXT, RETURN_TEXT
from crowdraise.funding.webhooks import DEFAULT_FAILURE_TEXT, FAILURE_TEXT
from crowdraise.ledger.models import JournalEntry
from crowdraise.notifications import notify
from crowdraise.onboarding.eligibility import assert_financial_eligible
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.types import ProviderEvent
from crowdraise.payments.webhooks import HandlerResult, uuid_or_none
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)


def is_processing(distribution: Distribution) -> bool:
    """The founder's bank debit is on its way: nothing about the amount may change now."""
    return distribution.status == c.FUNDING and distribution.payment_started_at is not None


def _invalid_status(status: str) -> DomainError:
    return DomainError(
        "invalid_status_transition",
        f"This is not possible while the distribution is {status}.",
        409,
        {"status": status},
    )


def _ids(distribution: Distribution) -> dict[str, str]:
    return {"distribution_id": str(distribution.pk), "startup_id": str(distribution.startup_id)}


def _tell_founder(distribution: Distribution, event_type: str, body: str, key: str) -> None:
    notify(
        distribution.startup.owner_id,
        event_type,
        body=body,
        payload=_ids(distribution),
        path=f"/distributions/{distribution.pk}",
        dedupe_key=key,
    )


# --- approval and the payment link -----------------------------------------------------------------------------------


def approve(user: User, distribution_id: UUID) -> Distribution:
    """`computed` → `approved`, then the payment link. If the processor is down the distribution stays `approved`
    and `funding_link` gets the link later."""
    services.owned(user, distribution_id)
    gate.assert_enabled()
    assert_financial_eligible(user)
    with transaction.atomic():
        distribution = Distribution.objects.select_for_update().get(pk=distribution_id)
        if distribution.status != c.COMPUTED:
            raise _invalid_status(distribution.status)
        distribution.status, distribution.approved_at = c.APPROVED, timezone.now()
        distribution.save(update_fields=["status", "approved_at", "updated_at"])
        audit.record(
            actor=user,
            action="distribution.approved",
            target_type="distribution",
            target_id=distribution.pk,
            data={**_ids(distribution), "distributable_minor": distribution.distributable_minor},
        )
    try:
        return _request_payment(distribution_id)
    except (ProviderError, ProviderUnavailable) as exc:
        logger.warning(
            "distributions.funding_link_failed",
            extra={"distribution_id": str(distribution_id), "error": type(exc).__name__},
        )
        return services.get(user, distribution_id)


def funding_link(user: User, distribution_id: UUID) -> Distribution:
    """Create or refresh the payment link of an approved distribution."""
    services.owned(user, distribution_id)
    gate.assert_enabled()
    assert_financial_eligible(user)
    try:
        return _request_payment(distribution_id)
    except ProviderError as exc:
        raise ProviderUnavailable("payments") from exc


def _live(distribution: Distribution) -> bool:
    return bool(
        distribution.funding_provider_ref
        and not distribution.payment_failure
        and distribution.funding_expires_at is not None
        and distribution.funding_expires_at > timezone.now() + c.REQUEST_REUSE_MARGIN
    )


def _clear_request(distribution: Distribution) -> list[str]:
    """Forget the current payment request; the next one uses a new attempt."""
    distribution.attempt += 1
    distribution.funding_provider_ref = distribution.funding_link_url = distribution.payment_failure = ""
    distribution.funding_expires_at = distribution.payment_started_at = None
    distribution.processing_cost_minor = 0
    return [
        "attempt",
        "funding_provider_ref",
        "funding_link_url",
        "payment_failure",
        "funding_expires_at",
        "payment_started_at",
        "processing_cost_minor",
        "updated_at",
    ]


def _request_payment(distribution_id: UUID) -> Distribution:
    with transaction.atomic():
        row = Distribution.objects.select_for_update().get(pk=distribution_id)
        if row.status not in (c.APPROVED, c.FUNDING):
            raise _invalid_status(row.status)
        if is_processing(row):
            raise DomainError("payment_processing", "Your payment is being processed.", 409)
        if _live(row):
            return row
        if row.funding_provider_ref:
            row.save(update_fields=_clear_request(row))
        attempt, amount = row.attempt, row.distributable_minor
    provider = payments.provider()
    cost = provider.estimate_processing_cost(amount_minor=amount, currency=row.currency, method=c.FUNDING_METHOD)
    page = f"{settings.FRONTEND_BASE_URL}/distributions/{row.pk}"
    request = provider.create_payment_request(
        amount_minor=amount + cost,
        currency=row.currency,
        method=c.FUNDING_METHOD,
        metadata={
            "kind": c.WEBHOOK_KIND,
            "distribution_id": str(row.pk),
            "attempt": str(attempt),
            "transfer_group": row.transfer_group,
            "cost_minor": str(cost),
        },
        success_url=f"{page}?payment=success",
        cancel_url=f"{page}?payment=cancel",
        idempotency_key=f"dist-fund:{row.pk}:{attempt}",
    )
    with transaction.atomic():
        row = Distribution.objects.select_for_update().get(pk=distribution_id)
        if row.status not in (c.APPROVED, c.FUNDING) or row.attempt != attempt or row.distributable_minor != amount:
            raise _invalid_status(row.status)  # corrected or paid meanwhile; this request stays unused
        row.funding_provider_ref, row.funding_link_url = request.id, request.url
        row.funding_expires_at, row.processing_cost_minor = request.expires_at, cost
        row.status, row.payment_failure = c.FUNDING, ""
        row.save(
            update_fields=[
                "funding_provider_ref",
                "funding_link_url",
                "funding_expires_at",
                "processing_cost_minor",
                "status",
                "payment_failure",
                "updated_at",
            ]
        )
        audit.record(
            actor=None,
            action="distribution.payment_requested",
            target_type="distribution",
            target_id=row.pk,
            data={**_ids(row), "attempt": attempt},
        )
    logger.info("distributions.payment_requested", extra={"distribution_id": str(row.pk), "attempt": attempt})
    return row


def reopen_after_correction(distribution: Distribution) -> None:
    """An amount changed before the founder paid (row locked by the caller). An approval covers fixed amounts, so an
    approved distribution needs a new one and its open payment request no longer counts. Nothing left: cancelled."""
    if distribution.distributable_minor == 0:
        distribution.save(update_fields=[*_clear_request(distribution), *_set_status(distribution, c.CANCELLED)])
        return
    if distribution.status not in (c.APPROVED, c.FUNDING):
        return
    distribution.approved_at = None
    distribution.save(
        update_fields=[*_clear_request(distribution), *_set_status(distribution, c.COMPUTED), "approved_at"]
    )
    _tell_founder(
        distribution,
        "distribution.computed",
        "An amount in your distribution changed after a review. Please check it and approve it again.",
        f"distribution.computed:{distribution.pk}:{distribution.attempt}",
    )


def _set_status(distribution: Distribution, status: str) -> list[str]:
    distribution.status = status
    return ["status"]


# --- webhooks (kind `distribution`) ----------------------------------------------------------------------------------


def handle_payment(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    handlers = {
        "payment_request.succeeded": _succeeded,
        "payment_request.processing": _processing,
        "payment_request.failed": _failed,
        "payment_request.returned": _returned,
    }
    handler = handlers.get(event.type)
    return handler(event, record) if handler is not None else HandlerResult("ignored", False)


def _find(event: ProviderEvent) -> Distribution | None:
    found = uuid_or_none((event.data.get("metadata") or {}).get("distribution_id"))
    if found is None:
        return None
    return Distribution.objects.select_for_update(of=("self",)).select_related("startup").filter(pk=found).first()


def _is_current(event: ProviderEvent, distribution: Distribution) -> bool:
    ref = str(event.data.get("payment_request_id") or "")
    return bool(ref) and ref == distribution.funding_provider_ref


def _unapplied(event: ProviderEvent, record: PaymentEvent, result: str, reason: str) -> HandlerResult:
    """Money that fits nothing here is parked with FUND's unmatched payments (DIST-A13)."""
    events.emit(
        "payment.event_unapplied",
        {
            "payment_event_id": str(record.pk),
            "reason": reason,
            "charge_id": str(event.data.get("charge_id") or ""),
        },
        dedupe_key=f"payment.event_unapplied:{record.pk}",
    )
    logger.warning("distributions.payment_unapplied", extra={"payment_event_id": str(record.pk), "reason": reason})
    return HandlerResult(result, False, reason)


def _succeeded(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    data, distribution = event.data, _find(event)
    charge_id = str(data.get("charge_id") or "")
    if distribution is None:
        return _unapplied(event, record, "unmatched", "unknown_reference")
    if charge_id and charge_id == distribution.funding_charge_id:
        return HandlerResult("ignored", False)
    if not _is_current(event, distribution):
        return _unapplied(event, record, "unmatched", "superseded_request")
    if distribution.status != c.FUNDING:
        return _unapplied(event, record, "unmatched", "already_paid")
    if data.get("amount_minor") != distribution.total_due_minor:
        return _unapplied(event, record, "mismatch", "amount_mismatch")
    if str(data.get("currency") or "").upper() != distribution.currency:
        return _unapplied(event, record, "mismatch", "currency_mismatch")

    entry = _post_in(distribution)
    distribution.status, distribution.funded_at = c.EXECUTING, timezone.now()
    distribution.funding_charge_id, distribution.payment_started_at = charge_id, None
    distribution.payment_failure = ""
    distribution.save(
        update_fields=[
            "status",
            "funded_at",
            "funding_charge_id",
            "payment_started_at",
            "payment_failure",
            "updated_at",
        ]
    )
    audit.record(
        actor=None,
        action="distribution.funded",
        target_type="distribution",
        target_id=distribution.pk,
        data={**_ids(distribution), "attempt": distribution.attempt},
    )
    events.emit(
        "distribution.funded",
        _ids(distribution),
        dedupe_key=f"distribution.funded:{distribution.pk}:{distribution.attempt}",
    )
    _tell_founder(
        distribution,
        "payment.succeeded",
        f"Your payment of {money.format(distribution.total_due_minor, distribution.currency)} was received. "
        "The money is now sent to your investors.",
        f"payment.succeeded:{event.id}",
    )
    logger.info("distributions.funded", extra={"distribution_id": str(distribution.pk)})
    return HandlerResult("applied", True, entry=entry)


def _post_in(distribution: Distribution) -> JournalEntry | None:
    """One entry per allocation, each with its contract, plus one for the processing cost."""
    currency = distribution.currency
    clearing = ledger.account("provider_clearing", ("platform", None), currency)
    waiting = ledger.account("distribution_clearing", ("distribution", distribution.pk), currency)
    first: JournalEntry | None = None
    for allocation in distribution.allocations.filter(amount_minor__gt=0).order_by("created_at", "id"):
        entry = ledger.post(
            "distribution_in",
            (c.REF_ALLOCATION, allocation.pk),
            [(clearing, -allocation.amount_minor), (waiting, allocation.amount_minor)],
            f"dist-in:{allocation.pk}:{distribution.attempt}",
            contract_id=allocation.contract_id,
            memo="Distribution paid in by the founder",
        )
        first = first or entry
    if distribution.processing_cost_minor:
        costs = ledger.account("processing_costs", ("platform", None), currency)
        ledger.post(
            "distribution_in",
            ("distribution", distribution.pk),
            [(clearing, -distribution.processing_cost_minor), (costs, distribution.processing_cost_minor)],
            f"dist-cost:{distribution.pk}:{distribution.attempt}",
            memo="Processing cost of a distribution payment",
        )
    return first


def _processing(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    distribution = _find(event)
    if distribution is None or distribution.status != c.FUNDING or not _is_current(event, distribution):
        return HandlerResult("ignored", False)
    if distribution.payment_started_at is None:
        distribution.payment_started_at = timezone.now()
        distribution.save(update_fields=["payment_started_at", "updated_at"])
    return HandlerResult("processing_noted", False)


def _failed(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    distribution = _find(event)
    if distribution is None or distribution.status != c.FUNDING or not _is_current(event, distribution):
        return HandlerResult("ignored", False)
    text = FAILURE_TEXT.get(str(event.data.get("failure_code") or ""), DEFAULT_FAILURE_TEXT)
    distribution.payment_failure, distribution.payment_started_at = text, None
    distribution.save(update_fields=["payment_failure", "payment_started_at", "updated_at"])
    _tell_founder(
        distribution,
        "payment.failed",
        f"Your payment for the distribution failed. {text} Please pay again from the distribution page.",
        f"payment.failed:{event.id}",
    )
    return HandlerResult("failed_applied", True)


def _returned(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    """The founder's bank took the payment back. Before any investor money left, everything is undone and the founder
    pays again. After that, nothing is undone: the rest is held and an Admin takes over (DIST-Q4)."""
    distribution = _find(event)
    charge_id = str(event.data.get("charge_id") or "")
    if (
        distribution is None
        or not charge_id
        or charge_id != distribution.funding_charge_id
        or distribution.status not in c.FUNDED
    ):
        return HandlerResult("ignored", False, unmatched_reason="unknown_return")
    rows = list(distribution.allocations.select_for_update().order_by("created_at", "id"))
    # A transfer whose answer never came may have moved the money, and a refund to the founder has moved some.
    money_left = (
        any(a.status == c.A_SENT or a.transfer_started_at is not None for a in rows) or distribution.refunds.exists()
    )
    if money_left:
        return _return_too_late(distribution, record)

    reversal: JournalEntry | None = None
    refs = [a.pk for a in rows] + [distribution.pk]
    for entry in JournalEntry.objects.filter(kind="distribution_in", ref_id__in=refs, reversals__isnull=True):
        reversal = ledger.reverse(entry, idempotency_key=f"dist-return:{entry.pk}", reason="ACH return")
    code = str(event.data.get("return_code") or "")
    text = RETURN_TEXT.get(code, DEFAULT_RETURN_TEXT)
    fields = _clear_request(distribution)
    distribution.status, distribution.funded_at, distribution.completed_at = c.FUNDING, None, None
    distribution.funding_charge_id, distribution.payment_failure = "", text
    distribution.save(update_fields=[*fields, "status", "funded_at", "completed_at", "funding_charge_id"])
    audit.record(
        actor=None,
        action="distribution.payment_returned",
        target_type="distribution",
        target_id=distribution.pk,
        data={**_ids(distribution), "return_code": code[:10], "undone": True},
    )
    _tell_founder(
        distribution,
        "payment.returned",
        f"{text} Nothing was sent to your investors. Please pay the distribution again.",
        f"payment.returned:{record.pk}",
    )
    logger.warning("distributions.payment_returned", extra={"distribution_id": str(distribution.pk)})
    return HandlerResult("return_applied", True, entry=reversal)


def _return_too_late(distribution: Distribution, record: PaymentEvent) -> HandlerResult:
    for allocation in distribution.allocations.filter(status__in=c.HOLDABLE):
        payout_holds.create(
            scope=c.SCOPE_ALLOCATION,
            target_id=allocation.pk,
            source=c.SRC_ADMIN,
            reason="The founder's payment was returned by the bank after part of it was paid out.",
            reason_code="payment_returned",
        )
    audit.record(
        actor=None,
        action="distribution.payment_returned",
        target_type="distribution",
        target_id=distribution.pk,
        data={**_ids(distribution), "undone": False},
    )
    alerts.notify_admins(
        "transfer.failed",
        body="A founder's distribution payment was returned by the bank after investor money had left. The unpaid "
        "part is on hold; please recover the money from the founder.",
        payload=_ids(distribution),
        area=c.ADMIN_AREA,
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.returned:{record.pk}",
    )
    _tell_founder(
        distribution,
        "payment.returned",
        "Your bank returned the payment for the distribution after investors were paid. Our team will contact you.",
        f"payment.returned:{record.pk}",
    )
    logger.error("distributions.return_after_transfer", extra={"distribution_id": str(distribution.pk)})
    return HandlerResult("return_needs_admin", False)


# --- reminders (daily) -----------------------------------------------------------------------------------------------


def remind_unpaid(now: Any = None) -> int:
    """14 days after approval the founder is reminded once, after 30 days the admins are told once."""
    now = now or timezone.now()
    count = 0
    unpaid = Distribution.objects.filter(status__in=(c.APPROVED, c.FUNDING), payment_started_at__isnull=True)
    for row in unpaid.exclude(approved_at=None).select_related("startup").order_by("approved_at"):
        assert row.approved_at is not None  # noqa: S101 - filtered above
        days = (now - row.approved_at).days
        if days < c.FOUNDER_REMINDER_DAYS:
            continue
        key = f"{row.pk}:{row.approved_at.date().isoformat()}"
        with transaction.atomic():
            _tell_founder(
                row,
                "distribution.funding_reminder",
                f"Your approved distribution of {money.format(row.distributable_minor, row.currency)} is not paid yet. "
                "Your investors are waiting for it.",
                f"distribution.funding_reminder:{key}",
            )
            if days >= c.ADMIN_ALERT_DAYS:
                alerts.notify_admins(
                    "distribution.funding_reminder",
                    body=f"A distribution was approved {c.ADMIN_ALERT_DAYS} days ago and is still not paid.",
                    payload=_ids(row),
                    area=c.ADMIN_AREA,
                    path=f"/distributions/{row.pk}",
                    dedupe_key=f"distribution.unpaid:{key}",
                )
        count += 1
    return count
