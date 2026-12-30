"""Money back to the founder when an allocation was lowered after they had paid (DIST-F05 item 5, DIST-A15).

The processor refunds the founder's charge; only then the ledger entry `refund` is posted. One automatic retry after
`MONEY_RETRY_DELAY_SECONDS`, then an Admin confirms every further attempt (A-23). The processing cost is not refunded.
"""

import logging
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction

from crowdraise import ledger, payments
from crowdraise.audit import services as audit
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation, DistributionRefund, PayoutHold
from crowdraise.funding import alerts, retries
from crowdraise.notifications import notify
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.types import ProviderEvent
from crowdraise.payments.webhooks import HandlerResult
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)
RETRY_KIND = "refund"


def create(
    distribution: Distribution, allocation: DistributionAllocation, hold: PayoutHold, amount_minor: int
) -> DistributionRefund:
    """Inside the correction's transaction: record what goes back and start it after the commit."""
    refund = DistributionRefund.objects.create(
        distribution=distribution,
        allocation=allocation,
        hold=hold,
        amount_minor=amount_minor,
        currency=distribution.currency,
    )
    _enqueue(refund.pk)
    return refund


def _enqueue(refund_id: UUID, *, countdown: int | None = None) -> None:
    from crowdraise.distributions.tasks import execute_refund_task

    def send() -> None:
        if countdown:
            execute_refund_task.apply_async(args=(str(refund_id),), countdown=countdown)
        else:
            execute_refund_task.delay(str(refund_id))

    transaction.on_commit(send)


def _call(refund: DistributionRefund) -> tuple[bool, str, str, bool]:
    """One provider refund: `(succeeded, ref, error, definite)`. An unclear answer keeps the key."""
    try:
        result = payments.provider().refund(
            payment_request_id=refund.distribution.funding_provider_ref,
            amount_minor=refund.amount_minor,
            currency=refund.currency,
            source_financial_account_id=None,
            transfer_group=refund.distribution.transfer_group,
            reason="distribution_correction",
            idempotency_key=refund.provider_key,
        )
    except ProviderUnavailable:
        return False, "", "provider_unavailable", False
    except ProviderError as exc:
        return False, "", (str(exc) or "provider_error")[:50], False
    except DomainError as exc:
        return False, "", exc.code[:50], True
    if result.status == "succeeded":
        return True, result.id, "", True
    return False, result.id, (result.failure_code or "failed")[:50], True


def execute(refund_id: UUID, *, automatic: bool = True) -> bool:
    """One attempt. `automatic=False` is an Admin-confirmed one. True when the money went back."""
    refund = DistributionRefund.objects.select_related("distribution").filter(pk=refund_id).first()
    if refund is None or refund.status == c.REFUND_SUCCEEDED:
        return refund is not None
    if refund.status == c.REFUND_FAILED and automatic:
        with transaction.atomic():
            _ask_admin(refund)  # the request may have been lost
        return False
    ok, ref, code, definite = _call(refund)
    if ok:
        complete(refund.pk, ref)
        return True
    _failed(refund.pk, code, definite=definite, automatic=automatic, provider_ref=ref)
    return False


def complete(refund_id: UUID, provider_ref: str) -> None:
    """The processor sent the money back: post the ledger and tell the founder. Once."""
    with transaction.atomic():
        refund = DistributionRefund.objects.select_for_update().get(pk=refund_id)
        if refund.status == c.REFUND_SUCCEEDED:
            return
        distribution = Distribution.objects.select_related("startup").get(pk=refund.distribution_id)
        contract_id = DistributionAllocation.objects.values_list("contract_id", flat=True).get(pk=refund.allocation_id)
        waiting = ledger.account("distribution_clearing", ("distribution", distribution.pk), refund.currency)
        clearing = ledger.account("provider_clearing", ("platform", None), refund.currency)
        refund.journal_entry = ledger.post(
            "refund",
            (c.REF_REFUND, refund.pk),
            [(waiting, -refund.amount_minor), (clearing, refund.amount_minor)],
            f"dist-refund:{refund.pk}",
            contract_id=contract_id,
            memo="Distribution correction returned to the founder",
        )
        refund.status, refund.provider_ref, refund.last_error = c.REFUND_SUCCEEDED, provider_ref, ""
        refund.save(update_fields=["status", "provider_ref", "last_error", "journal_entry", "updated_at"])
        retries.cancel_open(RETRY_KIND, refund.pk)
        ids = {"distribution_id": str(distribution.pk), "refund_id": str(refund.pk)}
        audit.record(
            actor=None,
            action="distribution.refunded",
            target_type="distribution_refund",
            target_id=refund.pk,
            data={**ids, "amount_minor": refund.amount_minor},
        )
        notify(
            distribution.startup.owner_id,
            "refund.completed",
            body=f"{money.format(refund.amount_minor, refund.currency)} of your distribution payment was refunded to "
            "your bank account, because one investor's amount was lowered.",
            payload=ids,
            path=f"/distributions/{distribution.pk}",
            dedupe_key=f"refund.completed:{refund.pk}",
        )
    logger.info("distributions.refunded", extra={"refund_id": str(refund_id)})


def _failed(refund_id: UUID, code: str, *, definite: bool, automatic: bool, provider_ref: str = "") -> None:
    with transaction.atomic():
        refund = DistributionRefund.objects.select_for_update().get(pk=refund_id)
        if refund.status == c.REFUND_SUCCEEDED:
            return
        refund.attempts += 1
        refund.last_error = code[:200]
        refund.provider_ref = provider_ref or refund.provider_ref
        refund.key_version += int(definite)
        again = automatic and refund.attempts < c.AUTO_ATTEMPTS
        refund.status = c.REFUND_PENDING if again else c.REFUND_FAILED
        refund.save(update_fields=["attempts", "last_error", "provider_ref", "key_version", "status", "updated_at"])
        if again:
            _enqueue(refund.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        elif automatic:
            _ask_admin(refund)
    logger.warning("distributions.refund_failed", extra={"refund_id": str(refund_id), "error": code})


def _ask_admin(refund: DistributionRefund) -> None:
    contract_id = DistributionAllocation.objects.values_list("contract_id", flat=True).get(pk=refund.allocation_id)
    retries.request_retry(
        RETRY_KIND, c.REF_REFUND, refund.pk, contract_id=contract_id, error=refund.last_error or "failed"
    )


def retry_executor(request: Any) -> bool:
    """`retries` executor for `("refund", "distribution_refund")`: one Admin-confirmed attempt."""
    return execute(request.ref_id, automatic=False)


def latest_error(ref_id: UUID) -> str:
    return DistributionRefund.objects.filter(pk=ref_id).values_list("last_error", flat=True).first() or ""


def handle_refund_event(event: ProviderEvent, record: PaymentEvent) -> HandlerResult | None:
    """Registered with FUND's `refund.` handler (DIST-A25). None: not one of ours."""
    ref = str(event.data.get("id") or event.data.get("refund_id") or "")
    refund = DistributionRefund.objects.filter(provider_ref=ref).first() if ref else None
    if refund is None:
        return None
    status = str(event.data.get("status") or event.type.split(".", 1)[-1])
    if refund.status == c.REFUND_SUCCEEDED:
        if status != "failed":
            return HandlerResult("ignored", False)
        # The ledger says the founder has it; only a person can find out what really happened.
        alerts.notify_admins(
            "transfer.failed",
            body="The bank reports a founder refund as failed that was already completed. Please check it.",
            payload={"distribution_id": str(refund.distribution_id), "refund_id": str(refund.pk)},
            area=c.ADMIN_AREA,
            path=f"/distributions/{refund.distribution_id}",
            dedupe_key=f"distribution.refund_reversed:{refund.pk}",
        )
        logger.error("distributions.refund_failed_after_success", extra={"refund_id": str(refund.pk)})
        return HandlerResult("refund_needs_admin", False)
    if status == "succeeded":
        complete(refund.pk, ref)
        return HandlerResult("refund_succeeded", True)
    if status == "failed":
        _failed(refund.pk, str(event.data.get("failure_code") or "failed")[:50], definite=True, automatic=True)
        return HandlerResult("refund_failed", True)
    return HandlerResult("ignored", False)
