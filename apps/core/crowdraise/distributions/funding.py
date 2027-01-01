"""Approval, founder funding and returns to the founder (DIST-F05, spec §8 M8.7, module rules 4 and 14).

The founder pays the total plus the processing cost by ACH. Only a verified `payment_request.succeeded` moves a
distribution to `executing`, with one `distribution_in` entry per allocation (DIST-A14). Lock order: distribution,
then allocation.
"""

import logging
from datetime import datetime, timedelta
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import events, ledger
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import constants as c
from crowdraise.distributions.access import not_found, parse_id
from crowdraise.distributions.models import (
    Distribution,
    DistributionAllocation,
    DistributionRefund,
    PayoutHold,
)
from crowdraise.funding import alerts, gate, retries
from crowdraise.notifications import notify
from crowdraise.onboarding.eligibility import assert_financial_eligible
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.services import provider
from crowdraise.payments.types import ProviderEvent
from crowdraise.payments.webhooks import HandlerResult, uuid_or_none
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)

_METHOD = "ach_debit"
_LINKABLE = (c.APPROVED, c.FUNDING)
_OPEN_REQUEST = ("requires_payment_method", "processing")


def processing_cost(total_minor: int) -> int:
    """The cost to add so that the processor's fee on the whole payment (total plus cost) is covered."""
    cost = 0
    while True:
        needed = provider().estimate_processing_cost(amount_minor=total_minor + cost, currency="USD", method=_METHOD)
        if needed <= cost:
            return cost
        cost = needed


def _bad_status(status: str) -> DomainError:
    return DomainError("invalid_status_transition", "This distribution can't be changed now.", 409, {"status": status})


def _owned(user: User, distribution_id: str) -> Distribution:
    row = (
        Distribution.objects.select_for_update(of=("self",))
        .select_related("startup")
        .filter(pk=parse_id(distribution_id), startup__owner=user)
        .first()
    )
    if row is None:
        raise not_found()
    return row


def approve(user: User, distribution_id: str) -> Distribution:
    """`computed` → `approved`, then ask the processor for the payment link (outside the transaction)."""
    with transaction.atomic():
        distribution = _owned(user, distribution_id)
        gate.assert_enabled()
        assert_financial_eligible(user)
        if distribution.status != c.COMPUTED:
            raise _bad_status(distribution.status)
        distribution.status, distribution.approved_at = c.APPROVED, timezone.now()
        distribution.reminded_at = distribution.escalated_at = None
        distribution.save()
        audit.record(
            actor=user,
            action="distribution.approved",
            target_type="distribution",
            target_id=distribution.pk,
            data={"distribution_id": str(distribution.pk)},
        )
    return create_link(distribution.pk)


def refresh_link(user: User, distribution_id: str) -> Distribution:
    with transaction.atomic():
        distribution = _owned(user, distribution_id)
        gate.assert_enabled()
        assert_financial_eligible(user)
        if distribution.status not in _LINKABLE:
            raise _bad_status(distribution.status)
    return create_link(distribution.pk)


def create_link(distribution_id: Any) -> Distribution:
    """Make (or keep) the live payment request. A processor failure leaves the distribution as it is."""
    with transaction.atomic():
        distribution = Distribution.objects.select_for_update().get(pk=distribution_id)
        if distribution.status not in _LINKABLE:
            return distribution
        current = distribution.funding_provider_ref
        distribution.funding_attempt += 1  # every new request gets its own provider key
        distribution.save(update_fields=["funding_attempt", "updated_at"])
    attempt, total = distribution.funding_attempt, distribution.distributable_minor
    try:
        if current and provider().get_payment_request(current).status in _OPEN_REQUEST:
            return distribution
        cost = processing_cost(total)
        url = f"{settings.FRONTEND_BASE_URL}/distributions/{distribution.pk}"
        request = provider().create_payment_request(
            amount_minor=total + cost,
            currency=distribution.currency,
            method=_METHOD,
            metadata={"kind": c.PAYMENT_KIND, "distribution_id": str(distribution.pk), "attempt": str(attempt)},
            success_url=f"{url}?result=success",
            cancel_url=f"{url}?result=cancel",
            idempotency_key=f"dist-fund:{distribution.pk}:{attempt}",
        )
    except (ProviderError, ProviderUnavailable):
        logger.warning("distributions.funding_link_failed", extra={"distribution_id": str(distribution.pk)})
        return Distribution.objects.get(pk=distribution.pk)
    with transaction.atomic():
        row = Distribution.objects.select_for_update().get(pk=distribution.pk)
        # A correction or a newer request since: this one is never shown, and money on it would be parked.
        if row.status in _LINKABLE and row.distributable_minor == total and row.funding_attempt == attempt:
            row.status = c.FUNDING
            row.funding_provider_ref, row.funding_link_url = request.id, request.url
            row.processing_cost_minor, row.payment_started_at = cost, None
            row.save()
    return row


def supersede(distribution: Distribution) -> None:
    """A correction changed the total after approval: drop the request and go back to `computed` (not saved)."""
    distribution.status = c.COMPUTED
    distribution.funding_provider_ref = distribution.funding_link_url = ""
    distribution.processing_cost_minor = 0
    distribution.approved_at = distribution.payment_started_at = None
    distribution.reminded_at = distribution.escalated_at = None


def ask_to_approve_again(distribution: Distribution) -> None:
    notify(
        distribution.startup.owner_id,
        "distribution.computed",
        body="An amount in your distribution was corrected. Please review and approve it again.",
        payload={"distribution_id": str(distribution.pk)},
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.reapprove:{distribution.pk}:{distribution.funding_attempt}",
    )


# --- webhooks -----------------------------------------------------------------------------------------------------


def _locked(event: ProviderEvent) -> Distribution | None:
    pk = uuid_or_none((event.data.get("metadata") or {}).get("distribution_id"))
    if pk is None:
        return None
    return Distribution.objects.select_for_update(of=("self",)).select_related("startup").filter(pk=pk).first()


def _unapplied(record: PaymentEvent, result: str, reason: str, charge_id: str) -> HandlerResult:
    """Money that fits nothing: parked for an Admin exactly as FUND does (DIST-A13)."""
    events.emit(
        "payment.event_unapplied",
        {"payment_event_id": str(record.pk), "reason": reason, "charge_id": charge_id},
        dedupe_key=f"payment.event_unapplied:{record.pk}",
    )
    logger.warning("distributions.payment_unapplied", extra={"payment_event_id": str(record.pk), "reason": reason})
    return HandlerResult(result, False, reason)


def _is_current(event: ProviderEvent, distribution: Distribution | None) -> bool:
    return distribution is not None and str(event.data.get("payment_request_id") or "") == (
        distribution.funding_provider_ref
    )


def _succeeded(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    data = event.data
    distribution = _locked(event)
    charge_id = str(data.get("charge_id") or "")
    if distribution is None:
        return _unapplied(record, "unmatched", "unknown_reference", charge_id)
    if charge_id and distribution.funding_charge_id == charge_id:
        return HandlerResult("ignored", False)
    if not _is_current(event, distribution):
        return _unapplied(record, "unmatched", "superseded_request", charge_id)
    if distribution.status != c.FUNDING:
        return _unapplied(record, "unmatched", "already_paid", charge_id)
    if data.get("amount_minor") != distribution.distributable_minor + distribution.processing_cost_minor:
        return _unapplied(record, "mismatch", "amount_mismatch", charge_id)
    if str(data.get("currency") or "").upper() != distribution.currency:
        return _unapplied(record, "mismatch", "currency_mismatch", charge_id)
    entry = _post_funding(distribution)
    distribution.status, distribution.funded_at = c.EXECUTING, timezone.now()
    distribution.funding_charge_id, distribution.payment_started_at = charge_id, None
    distribution.save()
    audit.record(
        actor=None,
        action="distribution.funded",
        target_type="distribution",
        target_id=distribution.pk,
        data={"distribution_id": str(distribution.pk)},
    )
    events.emit(
        "distribution.funded",
        {"distribution_id": str(distribution.pk), "startup_id": str(distribution.startup_id)},
        dedupe_key=f"distribution.funded:{distribution.pk}:{distribution.funding_attempt}",
    )
    return HandlerResult("distribution_funded", True, entry=entry)


def _clearing(distribution: Distribution) -> Any:
    return ledger.account("distribution_clearing", ("distribution", distribution.pk), distribution.currency)


def _platform(kind: str, currency: str) -> Any:
    return ledger.account(kind, ("platform", None), currency)


def _post_funding(distribution: Distribution) -> Any:
    """One entry per allocation (each with its contract) and one for the processing cost."""
    attempt, currency, entry = distribution.funding_attempt, distribution.currency, None
    for row in distribution.allocations.filter(amount_minor__gt=0).order_by("created_at", "id"):
        entry = ledger.post(
            "distribution_in",
            ("distribution_allocation", row.pk),
            [
                (_platform("provider_clearing", currency), -row.amount_minor),
                (_clearing(distribution), row.amount_minor),
            ],
            f"dist-in:{row.pk}:{attempt}",
            contract_id=row.contract_id,
            memo="Distribution funding",
        )
    cost = distribution.processing_cost_minor
    if cost:
        ledger.post(
            "distribution_in",
            ("distribution", distribution.pk),
            [(_platform("provider_clearing", currency), -cost), (_platform("processing_costs", currency), cost)],
            f"dist-cost:{distribution.pk}:{attempt}",
            memo="Distribution processing cost",
        )
    return entry


def _processing(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    distribution = _locked(event)
    if distribution is not None and distribution.status == c.FUNDING and _is_current(event, distribution):
        distribution.payment_started_at = distribution.payment_started_at or timezone.now()
        distribution.save(update_fields=["payment_started_at", "updated_at"])
        return HandlerResult("processing_noted", False)
    return HandlerResult("ignored", False)


def _failed(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    distribution = _locked(event)
    if distribution is None or distribution.status != c.FUNDING or not _is_current(event, distribution):
        return HandlerResult("ignored", False)
    distribution.payment_started_at = None
    distribution.save(update_fields=["payment_started_at", "updated_at"])
    notify(
        distribution.startup.owner_id,
        "payment.failed",
        body="Your payment for the distribution failed. Please get a new payment link and pay again.",
        payload={"distribution_id": str(distribution.pk)},
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"payment.failed:{event.id}",
    )
    return HandlerResult("failed_applied", True)


def _returned(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    """ACH return after success. Before any money left, undo the funding; afterwards only hold and alert."""
    distribution = _locked(event)
    charge_id = str(event.data.get("charge_id") or "")
    if distribution is None or not charge_id or distribution.funding_charge_id != charge_id:
        return HandlerResult("ignored", False)
    rows = list(distribution.allocations.select_for_update().order_by("created_at", "id"))
    moved = any(r.status == c.SENT or r.transfer_started_at for r in rows) or distribution.refunds.exists()
    audit.record(
        actor=None,
        action="distribution.payment_returned",
        target_type="distribution",
        target_id=distribution.pk,
        data={"distribution_id": str(distribution.pk), "money_already_left": moved},
    )
    if moved:
        _hold_after_return(distribution, rows)
        return HandlerResult("returned_after_transfer", True)
    attempt = distribution.funding_attempt
    keys = [f"dist-in:{r.pk}:{attempt}" for r in rows] + [f"dist-cost:{distribution.pk}:{attempt}"]
    for entry in ledger.entries_for_keys(keys):
        ledger.reverse(entry, idempotency_key=f"dist-return:{entry.pk}", reason="The founder's bank returned it")
    distribution.status = c.FUNDING
    distribution.funding_charge_id = distribution.funding_provider_ref = distribution.funding_link_url = ""
    distribution.funded_at = None
    distribution.save()
    notify(
        distribution.startup.owner_id,
        "payment.returned",
        body="Your bank returned the distribution payment. Please get a new payment link and pay again.",
        payload={"distribution_id": str(distribution.pk)},
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"payment.returned:{event.id}",
    )
    return HandlerResult("returned_reversed", True)


def _hold_after_return(distribution: Distribution, rows: list[DistributionAllocation]) -> None:
    from crowdraise.distributions import payout_holds

    for row in rows:
        if row.status in (c.PENDING, c.HELD, c.FAILED) and not row.transfer_started_at:
            if row.status == c.FAILED:
                row.status = c.PENDING
                row.save(update_fields=["status", "updated_at"])
            payout_holds.create(
                scope=c.SCOPE_ALLOCATION,
                target_id=row.pk,
                source="admin",
                reason="The founder's payment was returned after transfers started.",
            )
    alerts.notify_admins(
        "payment.returned",
        body="A distribution payment was returned after money was sent on. Manual recovery is needed.",
        payload={"distribution_id": str(distribution.pk)},
        area=c.ADMIN_AREA,
        path=f"/admin/distributions/{distribution.pk}",
        dedupe_key=f"distribution.returned:{distribution.pk}",
    )


_HANDLERS = {
    "payment_request.succeeded": _succeeded,
    "payment_request.processing": _processing,
    "payment_request.failed": _failed,
    "payment_request.returned": _returned,
}


def handle_payment(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    handler = _HANDLERS.get(event.type)
    return handler(event, record) if handler else HandlerResult("ignored", False)


# --- money back to the founder after a correction -----------------------------------------------------------------


def start_refund(
    distribution: Distribution, allocation: DistributionAllocation, hold: PayoutHold, amount_minor: int
) -> None:
    refund = DistributionRefund.objects.create(
        distribution=distribution, allocation=allocation, hold=hold, amount_minor=amount_minor
    )
    _enqueue_refund(refund.pk)


def _enqueue_refund(refund_id: Any, *, countdown: float | None = None) -> None:
    from crowdraise.distributions.tasks import refund_task

    def go() -> None:
        refund_task.apply_async(args=(str(refund_id),), countdown=countdown or 0)

    transaction.on_commit(go)


def execute_refund(refund_id: Any, *, automatic: bool = True) -> bool:
    """One attempt to return the money; True when it is (or already was) returned."""
    refund = DistributionRefund.objects.select_related("distribution").filter(pk=refund_id).first()
    if refund is None:
        return False
    if refund.status == c.REFUND_SUCCEEDED:
        return True
    if automatic and refund.status == c.REFUND_FAILED:
        return False
    distribution = refund.distribution
    suffix = f"#r{refund.key_version}" if refund.key_version else ""
    ref, code, definite = "", "", False
    try:
        result = provider().refund(
            payment_request_id=distribution.funding_provider_ref,
            amount_minor=refund.amount_minor,
            currency=distribution.currency,
            source_financial_account_id=None,
            transfer_group=f"distribution_{distribution.pk}",
            reason="distribution_correction",
            idempotency_key=f"dist-refund:{refund.pk}{suffix}",
        )
        ref = result.id
        if result.status != "succeeded":
            code, definite = (result.failure_code or "failed")[:50], True
    except (ProviderError, ProviderUnavailable):
        code = "provider_error"
    except DomainError as exc:
        code, definite = exc.code[:50], True
    if not code:
        complete_refund(refund.pk, ref)
        return True
    _refund_failed(refund.pk, code, definite=definite, automatic=automatic, provider_ref=ref)
    return False


def complete_refund(refund_id: Any, provider_ref: str) -> None:
    with transaction.atomic():
        refund = (
            DistributionRefund.objects.select_for_update(of=("self",))
            .select_related("distribution", "allocation")
            .get(pk=refund_id)
        )
        if refund.status == c.REFUND_SUCCEEDED:
            return
        distribution = refund.distribution
        ledger.post(
            "refund",
            (c.REF_REFUND, refund.pk),
            [
                (_clearing(distribution), -refund.amount_minor),
                (_platform("provider_clearing", distribution.currency), refund.amount_minor),
            ],
            f"dist-refund:{refund.pk}",
            contract_id=refund.allocation.contract_id,
            memo="Returned to the founder after a correction",
        )
        refund.status, refund.provider_ref, refund.last_error = c.REFUND_SUCCEEDED, provider_ref, ""
        refund.save(update_fields=["status", "provider_ref", "last_error", "updated_at"])
        audit.record(
            actor=None,
            action="distribution.refunded",
            target_type="distribution_refund",
            target_id=refund.pk,
            data={"distribution_id": str(distribution.pk), "amount_minor": refund.amount_minor},
        )


def _refund_failed(refund_id: Any, code: str, *, definite: bool, automatic: bool, provider_ref: str) -> None:
    with transaction.atomic():
        refund = (
            DistributionRefund.objects.select_for_update(of=("self",)).select_related("allocation").get(pk=refund_id)
        )
        if refund.status == c.REFUND_SUCCEEDED:
            return
        refund.attempts += 1
        refund.last_error = code
        refund.provider_ref = provider_ref or refund.provider_ref
        refund.key_version += int(definite)
        retry = automatic and refund.attempts < c.AUTO_ATTEMPTS
        refund.status = c.REFUND_PENDING if retry else c.REFUND_FAILED
        refund.save()
        if retry:
            _enqueue_refund(refund.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        elif automatic:
            retries.request_retry(
                "refund", c.REF_REFUND, refund.pk, contract_id=refund.allocation.contract_id, error=code
            )


def retry_refund(request: Any) -> bool:
    """`retries` executor for distribution refunds: one Admin-confirmed attempt."""
    return execute_refund(request.ref_id, automatic=False)


def refund_amount(refund_id: Any) -> tuple[int, str] | None:
    rows = DistributionRefund.objects.filter(pk=refund_id)
    return rows.values_list("amount_minor", "distribution__currency").first()


def refund_error(refund_id: Any) -> str:
    return DistributionRefund.objects.filter(pk=refund_id).values_list("last_error", flat=True).first() or ""


def handle_refund_event(event: ProviderEvent, record: PaymentEvent) -> HandlerResult | None:
    """`refund.*` webhooks FUND does not know: ours, or None."""
    ref = str(event.data.get("id") or event.data.get("refund_id") or "")
    refund = DistributionRefund.objects.filter(provider_ref=ref).first() if ref else None
    if refund is None:
        return None
    status = str(event.data.get("status") or event.type.split(".", 1)[-1])
    if refund.status == c.REFUND_SUCCEEDED:
        if status == "failed":
            alerts.notify_admins(
                "transfer.failed",
                body="A refund to a founder that had succeeded is now reported as failed. Please check it.",
                payload={"distribution_id": str(refund.distribution_id)},
                area=c.ADMIN_AREA,
                dedupe_key=f"distribution.refund_contradiction:{refund.pk}",
            )
        return HandlerResult("ignored", False)
    if status == "succeeded":
        complete_refund(refund.pk, ref)
        return HandlerResult("refund_succeeded", True)
    if status == "failed":
        code = str(event.data.get("failure_code") or "failed")[:50]
        _refund_failed(refund.pk, code, definite=True, automatic=True, provider_ref=ref)
        return HandlerResult("refund_failed", True)
    return HandlerResult("ignored", False)


# --- reminders ----------------------------------------------------------------------------------------------------


def process_reminders(now: datetime | None = None) -> dict[str, int]:
    """Unpaid 14 days after approval: remind the founder once; after 30: alert admins once."""
    now = now or timezone.now()
    stats = {"reminded": 0, "escalated": 0}
    unpaid = Distribution.objects.filter(
        status__in=_LINKABLE, approved_at__lte=now - timedelta(days=c.REMIND_AFTER_DAYS)
    )
    for pk in list(unpaid.values_list("pk", flat=True)):
        with transaction.atomic():
            row = Distribution.objects.select_for_update(of=("self",)).select_related("startup").get(pk=pk)
            if row.status not in _LINKABLE or row.approved_at is None:
                continue
            payload = {"distribution_id": str(row.pk)}
            path = f"/distributions/{row.pk}"
            if row.reminded_at is None:
                row.reminded_at = now
                notify(
                    row.startup.owner_id,
                    "distribution.funding_reminder",
                    body="Your approved distribution has not been paid yet.",
                    payload=payload,
                    path=path,
                    dedupe_key=f"distribution.funding_reminder:{row.pk}:{row.approved_at.isoformat()}",
                )
                stats["reminded"] += 1
            if row.escalated_at is None and row.approved_at <= now - timedelta(days=c.ESCALATE_AFTER_DAYS):
                row.escalated_at = now
                alerts.notify_admins(
                    "distribution.funding_reminder",
                    body="A distribution has been approved but unpaid for 30 days.",
                    payload=payload,
                    area=c.ADMIN_AREA,
                    path=f"/admin{path}",
                    dedupe_key=f"distribution.funding_overdue:{row.pk}:{row.approved_at.isoformat()}",
                )
                stats["escalated"] += 1
            row.save(update_fields=["reminded_at", "escalated_at", "updated_at"])
    return stats
