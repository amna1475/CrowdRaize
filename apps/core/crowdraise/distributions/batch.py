"""Sending a paid distribution to the investors (DIST-F06, FR8.1.4, module rule 5).

Each allocation is one transfer from the platform balance to the investor's connected account, then a bank payout
through MILE's `Payout`. A transfer is claimed in a short transaction (`transfer_started_at`), made outside any
transaction, and recorded in a second one with its ledger entry `transfer_out`. The provider key is
`dist:{distribution}:{allocation}`: it stays the same after an unclear answer, so money can never move twice, and
changes (`#r<n>`) after a definite refusal. One investor's problem never delays the others.
"""

import logging
from datetime import datetime
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import ledger, payments
from crowdraise.audit import services as audit
from crowdraise.distributions import completion, payout_holds
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation
from crowdraise.funding import retries
from crowdraise.milestones import payouts
from crowdraise.milestones.models import PayoutAccount
from crowdraise.notifications import notify
from crowdraise.notifications.models import Notification
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)
RETRY_KIND = "transfer"


def run(distribution_id: UUID) -> dict[str, int]:
    """Send every allocation that can go now, then see whether the distribution is complete. Safe to repeat."""
    counts = {"sent": 0, "left": 0}
    if not Distribution.objects.filter(pk=distribution_id, status__in=c.FUNDED).exists():
        return counts
    waiting = DistributionAllocation.objects.filter(distribution_id=distribution_id, status=c.A_PENDING)
    for allocation_id in list(waiting.order_by("created_at", "id").values_list("pk", flat=True)):
        try:
            sent = send(allocation_id)
        except Exception:
            logger.exception("distributions.send_failed", extra={"allocation_id": str(allocation_id)})
            sent = False
        counts["sent" if sent else "left"] += 1
    completion.evaluate(distribution_id)
    return counts


def enqueue(distribution_id: UUID) -> None:
    from crowdraise.distributions.tasks import run_batch_task

    transaction.on_commit(lambda: run_batch_task.delay(str(distribution_id)))


def run_pending(investor_id: UUID | None = None) -> int:
    """Daily (06:00 UTC), and when an investor's account or hold clears: every paid distribution with something still
    to send, also completed ones whose held payment was released later."""
    waiting = DistributionAllocation.objects.filter(status=c.A_PENDING, distribution__status__in=c.FUNDED)
    if investor_id is not None:
        waiting = waiting.filter(investor_id=investor_id)
    ids = list(waiting.order_by("distribution_id").values_list("distribution_id", flat=True).distinct())
    for distribution_id in ids:
        run(distribution_id)
    return len(ids)


# --- one allocation --------------------------------------------------------------------------------------------------


def send(allocation_id: UUID, *, scheduled: bool = False, automatic: bool = True) -> bool:
    """Try to send one allocation. `scheduled` is its own automatic retry; `automatic=False` is an attempt an Admin
    confirmed. True when the investor's account has the money."""
    claimed = _claim(allocation_id, scheduled=scheduled, automatic=automatic)
    if claimed is None:
        return DistributionAllocation.objects.filter(pk=allocation_id, status=c.A_SENT).exists()
    allocation, connected_account_id = claimed
    ok, ref, code, definite = _transfer(allocation, connected_account_id)
    if ok:
        _record_sent(allocation.pk, ref)
        return True
    _record_failure(allocation.pk, code, definite=definite, automatic=automatic)
    return False


def _in_progress(allocation: DistributionAllocation, now: datetime) -> bool:
    """Another worker is calling the provider right now. An unclear answer that was recorded, or a worker that died
    long ago, may be tried again with the same key."""
    started = allocation.transfer_started_at
    return started is not None and not allocation.last_error and now - started < c.CLAIM_STALE


def _claim(allocation_id: UUID, *, scheduled: bool, automatic: bool) -> tuple[DistributionAllocation, str] | None:
    with transaction.atomic():
        distribution, allocation = payout_holds.locked_allocation(allocation_id)
        now = timezone.now()
        allowed = (c.A_PENDING,) if automatic else (c.A_PENDING, c.A_FAILED)
        if distribution.status not in c.FUNDED or allocation.status not in allowed or _in_progress(allocation, now):
            return None
        if automatic and allocation.attempts and not scheduled and not _retry_overdue(allocation, now):
            return None  # its own retry is already planned
        if payout_holds.active_for(c.SCOPE_ALLOCATION, allocation.pk):
            return None
        reasons = payouts.blockers(allocation.investor, None)
        if reasons:
            _wait(allocation, reasons[0], now)
            return None
        account = PayoutAccount.objects.get(user_id=allocation.investor_id)
        allocation.transfer_started_at, allocation.waiting_reason, allocation.last_error = now, "", ""
        allocation.save(update_fields=["transfer_started_at", "waiting_reason", "last_error", "updated_at"])
        allocation.distribution = distribution
        return allocation, account.provider_account_id


def _retry_overdue(allocation: DistributionAllocation, now: datetime) -> bool:
    """The planned retry should have run long ago (the queue lost it)."""
    return (now - allocation.updated_at).total_seconds() > 2 * settings.MONEY_RETRY_DELAY_SECONDS


def _wait(allocation: DistributionAllocation, reason: str, now: datetime) -> None:
    if allocation.waiting_reason != reason:
        allocation.waiting_reason = reason[:200]
        allocation.save(update_fields=["waiting_reason", "updated_at"])
    if reason == c.WAIT_NO_ACCOUNT:
        _ask_for_account(allocation, now)
    logger.info("distributions.allocation_waiting", extra={"allocation_id": str(allocation.pk), "reason": reason})


def _ask_for_account(allocation: DistributionAllocation, now: datetime) -> None:
    """At most one notice a week per investor, however many payments wait."""
    recent = Notification.objects.filter(
        user_id=allocation.investor_id, type="payout_account.needed", created_at__gt=now - c.ACCOUNT_NOTICE_EVERY
    )
    if recent.exists():
        return
    notify(
        allocation.investor_id,
        "payout_account.needed",
        body="Money from a distribution is waiting for you. Set up your payout account to receive it.",
        payload={"distribution_id": str(allocation.distribution_id)},
        path="/settings/payouts",
        dedupe_key=f"payout_account.needed:{now.date().isoformat()}",
    )


def _transfer(allocation: DistributionAllocation, connected_account_id: str) -> tuple[bool, str, str, bool]:
    """One provider transfer: `(succeeded, ref, error, definite)`."""
    distribution = allocation.distribution
    try:
        result = payments.provider().transfer_from_platform(
            connected_account_id=connected_account_id,
            amount_minor=allocation.amount_minor,
            currency=distribution.currency,
            transfer_group=distribution.transfer_group,
            source_charge_id=distribution.funding_charge_id or None,
            idempotency_key=allocation.provider_key,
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


def _record_sent(allocation_id: UUID, transfer_ref: str) -> None:
    """Ledger, status and the bank payout in one transaction. A hold placed while the money was moving cannot stop it
    any more; the allocation is `sent` because it is."""
    with transaction.atomic():
        distribution, allocation = payout_holds.locked_allocation(allocation_id)
        if allocation.status == c.A_SENT:
            return
        currency, amount = distribution.currency, allocation.amount_minor
        ledger.post(
            "transfer_out",
            (c.REF_ALLOCATION, allocation.pk),
            [
                (ledger.account("distribution_clearing", ("distribution", distribution.pk), currency), -amount),
                (ledger.account("provider_clearing", ("platform", None), currency), amount),
            ],
            f"dist-out:{allocation.pk}",
            contract_id=allocation.contract_id,
            memo="Distribution sent to the investor",
        )
        allocation.status, allocation.transfer_ref, allocation.sent_at = c.A_SENT, transfer_ref, timezone.now()
        allocation.attempts, allocation.waiting_reason, allocation.last_error = 0, "", ""
        allocation.transfer_started_at = None
        allocation.save(
            update_fields=[
                "status",
                "transfer_ref",
                "sent_at",
                "attempts",
                "waiting_reason",
                "last_error",
                "transfer_started_at",
                "updated_at",
            ]
        )
        payout = payouts.ensure_for_source(
            c.PAYOUT_SOURCE,
            allocation.pk,
            allocation.investor_id,
            amount,
            currency,
            f"payout:distribution:{allocation.pk}",
        )
        payouts.enqueue_send(payout.pk)
        retries.cancel_open(RETRY_KIND, allocation.pk)
        audit.record(
            actor=None,
            action="distribution.sent",
            target_type="distribution_allocation",
            target_id=allocation.pk,
            data={
                "distribution_id": str(distribution.pk),
                "contract_id": str(allocation.contract_id),
                "amount_minor": amount,
                "transfer_ref": transfer_ref,
            },
        )
    logger.info("distributions.allocation_sent", extra={"allocation_id": str(allocation_id)})


def _record_failure(allocation_id: UUID, code: str, *, definite: bool, automatic: bool) -> None:
    with transaction.atomic():
        distribution, allocation = payout_holds.locked_allocation(allocation_id)
        if allocation.status == c.A_SENT:
            return
        allocation.attempts += 1
        allocation.last_error = code[:200]
        if definite:
            allocation.key_version += 1
            allocation.transfer_started_at = None
        again = automatic and allocation.attempts < c.AUTO_ATTEMPTS
        if allocation.status != c.A_HELD:
            allocation.status = c.A_PENDING if again else c.A_FAILED
        allocation.save(
            update_fields=["attempts", "last_error", "key_version", "transfer_started_at", "status", "updated_at"]
        )
        if allocation.status == c.A_HELD:
            pass  # someone questioned it meanwhile; the release starts it again
        elif again:
            _enqueue_retry(allocation.pk)
        else:
            if distribution.status == c.EXECUTING:
                distribution.status = c.PARTIALLY_FAILED
                distribution.save(update_fields=["status", "updated_at"])
            if automatic:
                retries.request_retry(
                    RETRY_KIND,
                    c.REF_ALLOCATION,
                    allocation.pk,
                    contract_id=allocation.contract_id,
                    error=allocation.last_error,
                )
    logger.warning(
        "distributions.transfer_failed", extra={"allocation_id": str(allocation_id), "error": code, "final": not again}
    )


def _enqueue_retry(allocation_id: UUID) -> None:
    from crowdraise.distributions.tasks import send_allocation_task

    transaction.on_commit(
        lambda: send_allocation_task.apply_async(
            args=(str(allocation_id),), countdown=settings.MONEY_RETRY_DELAY_SECONDS
        )
    )


def retry_scheduled(allocation_id: UUID) -> bool:
    """The one automatic retry (task `distributions.send_allocation`)."""
    sent = send(allocation_id, scheduled=True)
    _evaluate_of(allocation_id)
    return sent


def retry_executor(request: Any) -> bool:
    """`retries` executor for `("transfer", "distribution_allocation")`: one Admin-confirmed attempt."""
    sent = send(request.ref_id, automatic=False)
    _evaluate_of(request.ref_id)
    return sent


def _evaluate_of(allocation_id: UUID) -> None:
    ids = DistributionAllocation.objects.filter(pk=allocation_id).values_list("distribution_id", flat=True)
    for distribution_id in ids:
        completion.evaluate(distribution_id)


def latest_error(ref_id: UUID) -> str:
    row = DistributionAllocation.objects.filter(pk=ref_id).only("last_error", "waiting_reason").first()
    return (row.last_error or row.waiting_reason) if row is not None else ""
