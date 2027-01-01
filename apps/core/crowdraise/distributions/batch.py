"""Paying a funded distribution (DIST-F06, spec §8 M8.8, module rules 5 to 7).

Each pending allocation is claimed under a row lock (`transfer_started_at`), sent with no transaction open, then
recorded. A claim whose outcome is unknown stays claimed, so no hold or correction can start, and is retried with
the same provider key. The key changes only after a definite failure.
"""

import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import ledger
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import completion, payout_holds
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation
from crowdraise.funding import retries
from crowdraise.milestones import constants as mc
from crowdraise.milestones import payouts
from crowdraise.milestones.models import PayoutAccount
from crowdraise.notifications import notify
from crowdraise.payments.services import provider
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)


def run(distribution_id: Any) -> dict[str, int]:
    """Send every allocation that can go. Safe to repeat and to run twice at once."""
    ids = DistributionAllocation.objects.filter(
        distribution_id=distribution_id, status=c.PENDING, distribution__status__in=c.PAYABLE
    ).order_by("created_at", "id")
    counts = {"sent": 0, "not_sent": 0}
    for allocation_id in list(ids.values_list("pk", flat=True)):
        try:  # one investor's problem never delays the others
            counts["sent" if send(allocation_id) else "not_sent"] += 1
        except Exception:
            counts["not_sent"] += 1
            logger.exception("distributions.transfer_error", extra={"allocation_id": str(allocation_id)})
    completion.evaluate(distribution_id)
    return counts


def run_pending() -> int:
    """Daily, and when something that blocked a payment ends: every distribution with a pending allocation."""
    ids = (
        DistributionAllocation.objects.filter(status=c.PENDING, distribution__status__in=c.PAYABLE)
        .values_list("distribution_id", flat=True)
        .distinct()
    )
    found = list(ids)
    for distribution_id in found:
        run(distribution_id)
    return len(found)


def run_for_investor(user_id: UUID) -> None:
    ids = DistributionAllocation.objects.filter(
        investor_id=user_id, status=c.PENDING, distribution__status__in=c.PAYABLE
    ).values_list("distribution_id", flat=True)
    for distribution_id in set(ids):
        run(distribution_id)


def _waiting_reason(investor: User) -> str:
    if not PayoutAccount.objects.filter(user_id=investor.pk, status=mc.PAYOUT_ACTIVE).exists():
        return c.WAIT_NO_PAYOUT_ACCOUNT
    reasons = payouts.blockers(investor, None)
    return reasons[0][:60] if reasons else ""


def _claim(allocation_id: Any, *, retry_failed: bool) -> tuple[Distribution, DistributionAllocation] | None:
    with transaction.atomic():
        locked = payout_holds.lock_allocation(allocation_id)
        if locked is None:
            return None
        distribution, row = locked
        wanted = (c.PENDING, c.FAILED) if retry_failed else (c.PENDING,)
        if distribution.status not in c.PAYABLE or row.status not in wanted:
            return None
        if payout_holds.active_for(c.SCOPE_ALLOCATION, row.pk):
            return None
        if not row.amount_minor:
            row.status = c.CANCELLED
            row.save(update_fields=["status", "updated_at"])
            return None
        stale = timezone.now() - timedelta(minutes=c.CLAIM_STALE_MINUTES)
        # A claim without an error is another worker's call in progress.
        if row.transfer_started_at and not row.last_error and row.transfer_started_at > stale:
            return None
        reason = _waiting_reason(row.investor)
        if reason:
            if row.waiting_reason != reason:
                row.waiting_reason = reason
                row.save(update_fields=["waiting_reason", "updated_at"])
            if reason == c.WAIT_NO_PAYOUT_ACCOUNT:
                _ask_for_account(row)
            return None
        row.transfer_started_at, row.last_error, row.waiting_reason = timezone.now(), "", ""
        row.save(update_fields=["transfer_started_at", "last_error", "waiting_reason", "updated_at"])
    return distribution, row


def _ask_for_account(row: DistributionAllocation) -> None:
    year, week, _ = timezone.now().isocalendar()  # at most one notice a week
    notify(
        row.investor_id,
        "payout_account.needed",
        body="A distribution is waiting for you. Set up your payout account to receive it.",
        payload={"distribution_id": str(row.distribution_id)},
        path=mc.PAYOUT_SETTINGS_PATH,
        dedupe_key=f"payout_account.needed:{row.investor_id}:{year}-{week}",
    )


def _call(distribution: Distribution, row: DistributionAllocation) -> tuple[str, str, bool]:
    """One transfer. Returns `(ref, error_code, definite)`; an empty error means the money moved."""
    account = PayoutAccount.objects.get(user_id=row.investor_id)
    suffix = f"#r{row.key_version}" if row.key_version else ""
    try:
        result = provider().transfer_from_platform(
            connected_account_id=account.provider_account_id,
            amount_minor=row.amount_minor,
            currency=distribution.currency,
            transfer_group=f"distribution_{distribution.pk}",
            source_charge_id=distribution.funding_charge_id or None,
            idempotency_key=f"dist:{distribution.pk}:{row.pk}{suffix}",
        )
    except ProviderUnavailable:
        return "", "provider_unavailable", False
    except ProviderError as exc:
        return "", (str(exc) or "provider_error")[:50], False
    except DomainError as exc:
        return "", exc.code[:50], True
    if result.status != "succeeded":
        return "", (result.failure_code or "failed")[:50], True
    return result.id, "", True


def send(allocation_id: Any, *, automatic: bool = True) -> bool:
    """One attempt for one allocation; True when it is (or already was) sent. `automatic=False` is an Admin retry."""
    claimed = _claim(allocation_id, retry_failed=not automatic)
    if claimed is None:
        return DistributionAllocation.objects.filter(pk=allocation_id, status=c.SENT).exists()
    ref, error, definite = _call(*claimed)
    with transaction.atomic():
        locked = payout_holds.lock_allocation(claimed[1].pk)
        assert locked is not None  # noqa: S101 - allocations are never deleted
        distribution, row = locked
        if row.status == c.SENT:
            return True
        if error:
            _failed(distribution, row, error, definite=definite, automatic=automatic)
        else:
            _sent(distribution, row, ref)
    completion.evaluate(distribution.pk)
    return not error


def _sent(distribution: Distribution, row: DistributionAllocation, ref: str) -> None:
    currency = distribution.currency
    ledger.post(
        "transfer_out",
        (c.REF_ALLOCATION, row.pk),
        [
            (ledger.account("distribution_clearing", ("distribution", distribution.pk), currency), -row.amount_minor),
            (ledger.account("provider_clearing", ("platform", None), currency), row.amount_minor),
        ],
        f"dist-out:{row.pk}",
        contract_id=row.contract_id,
        memo="Distribution to the investor",
    )
    row.status, row.transfer_ref = c.SENT, ref
    row.transfer_started_at, row.last_error, row.waiting_reason, row.attempts = None, "", "", 0
    row.save()
    payout = payouts.ensure_for_source(
        mc.SOURCE_DISTRIBUTION, row.pk, row.investor_id, row.amount_minor, currency, f"payout:distribution:{row.pk}"
    )
    payouts.enqueue_send(payout.pk)
    retries.cancel_open("transfer", row.pk)
    audit.record(
        actor=None,
        action="distribution.allocation_sent",
        target_type="distribution",
        target_id=distribution.pk,
        data={"allocation_id": str(row.pk), "amount_minor": row.amount_minor, "provider_ref": ref},
    )
    if distribution.status == c.COMPLETED:  # released after completion: its contract moves now
        completion.transition(distribution, row)


def _failed(
    distribution: Distribution, row: DistributionAllocation, error: str, *, definite: bool, automatic: bool
) -> None:
    row.attempts += 1
    row.last_error = error
    if definite:  # nothing moved: the next try is a new request and a hold may start again
        row.key_version += 1
        row.transfer_started_at = None
    if automatic and row.attempts < c.AUTO_ATTEMPTS:
        row.status = c.PENDING
        row.save()
        _enqueue_retry(row.pk)
    else:
        row.status = c.FAILED
        row.save()
        if distribution.status == c.EXECUTING:
            distribution.status = c.PARTIALLY_FAILED
            distribution.save(update_fields=["status", "updated_at"])
        if automatic:
            retries.request_retry("transfer", c.REF_ALLOCATION, row.pk, contract_id=row.contract_id, error=error)
    logger.warning(
        "distributions.transfer_failed",
        extra={"allocation_id": str(row.pk), "error": error, "attempts": row.attempts, "definite": definite},
    )


def _enqueue_retry(allocation_id: Any) -> None:
    from crowdraise.distributions.tasks import transfer_task

    def go() -> None:
        transfer_task.apply_async(args=(str(allocation_id),), countdown=settings.MONEY_RETRY_DELAY_SECONDS)

    transaction.on_commit(go)


def retry(request: Any) -> bool:
    """`retries` executor for distribution allocations: one Admin-confirmed attempt."""
    return send(request.ref_id, automatic=False)


def last_error(allocation_id: Any) -> str:
    return DistributionAllocation.objects.filter(pk=allocation_id).values_list("last_error", flat=True).first() or ""


def retry_amount(allocation_id: Any) -> tuple[int, str] | None:
    rows = DistributionAllocation.objects.filter(pk=allocation_id)
    return rows.values_list("amount_minor", "distribution__currency").first()
