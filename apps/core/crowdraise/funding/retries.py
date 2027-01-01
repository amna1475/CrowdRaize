"""Money retry requests (FUND-A5, REL-7): a failed money movement retries once automatically, then waits here for an
Admin to confirm each further attempt. Shared by FUND, MILE, DIST, MKT and ADMN (ADMN-F14 lists and confirms).

    retries.register_executor("transfer", fn)       # fn(request) -> bool, one attempt, never raises for a failure
    retries.request_retry("transfer", "treasury_move", move.id, contract_id=..., error="provider_error")
    retries.confirm(request, actor=admin_user, reason="Bank confirmed the account is open again.")
"""

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from crowdraise.audit import services as audit
from crowdraise.funding import alerts
from crowdraise.funding import constants as c
from crowdraise.funding.models import MoneyRetryRequest
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)

Executor = Callable[[MoneyRetryRequest], bool]
_EXECUTORS: dict[tuple[str, str | None], Executor] = {}
_ERROR_READERS: dict[str, Callable[[UUID], str]] = {}
AmountReader = Callable[[UUID], tuple[int, str] | None]
_AMOUNT_READERS: dict[str, AmountReader] = {}

_KIND_TEXT = {
    "refund": "A refund",
    "payout": "A payout",
    "transfer": "A transfer",
    "dispute_apply": "Applying a dispute decision",
}


def register_executor(kind: str, fn: Executor, *, ref_types: tuple[str, ...] | None = None) -> None:
    """`fn(request) -> bool` makes exactly one attempt; True when the money moved. With `ref_types`, `fn` runs only
    for requests about one of those; without, it is the kind's executor for every other ref type."""
    if kind not in c.RETRY_KINDS:
        raise ValueError(f"unknown retry kind {kind!r}")
    for ref_type in ref_types or (None,):
        _EXECUTORS[(kind, ref_type)] = fn


def executor_for(kind: str, ref_type: str | None = None) -> Executor | None:
    return _EXECUTORS.get((kind, ref_type)) or _EXECUTORS.get((kind, None))


def register_error_reader(ref_type: str, fn: Callable[[UUID], str]) -> None:
    """`fn(ref_id)` gives the error code of the last failed attempt on that row."""
    _ERROR_READERS[ref_type] = fn


def register_amount_reader(ref_type: str, fn: AmountReader) -> None:
    """`fn(ref_id)` gives (amount_minor, currency) of the money waiting on that row."""
    _AMOUNT_READERS[ref_type] = fn


def amount_of(request: MoneyRetryRequest) -> tuple[int, str] | None:
    """What an Admin is asked to type to confirm the request (ADMN-A45); None when it can't be told."""
    reader = _AMOUNT_READERS.get(request.ref_type)
    return reader(request.ref_id) if reader else None


def _snapshot(request: MoneyRetryRequest) -> dict[str, Any]:
    return {"status": request.status, "error": request.error, "auto_retried": request.auto_retried}


def open_request(kind: str, ref_id: UUID) -> MoneyRetryRequest | None:
    return MoneyRetryRequest.objects.filter(kind=kind, ref_id=ref_id, status=c.RETRY_AWAITING).first()


def request_retry(
    kind: str,
    ref_type: str,
    ref_id: UUID,
    *,
    contract_id: UUID | None,
    error: str,
    auto_retried: bool = True,
) -> MoneyRetryRequest:
    """Open a request for Admin confirmation; returns the open one when it already exists. Must run in a transaction
    (the admin alert is sent on commit)."""
    if kind not in c.RETRY_KINDS:
        raise ValueError(f"unknown retry kind {kind!r}")
    existing = open_request(kind, ref_id)
    if existing is not None:
        return existing
    try:
        with transaction.atomic():
            request = MoneyRetryRequest.objects.create(
                kind=kind,
                ref_type=ref_type[:40],
                ref_id=ref_id,
                contract_id=contract_id,
                error=error[:500],
                auto_retried=auto_retried,
            )
    except IntegrityError:
        raced = open_request(kind, ref_id)
        if raced is None:
            raise
        return raced
    audit.record(
        actor=None,
        action="money_retry.requested",
        target_type="money_retry_request",
        target_id=request.pk,
        data={"kind": kind, "ref_type": ref_type, "ref_id": str(ref_id), "error": request.error},
    )
    alerts.notify_admins(
        "transfer.failed",
        body=f"{_KIND_TEXT[kind]} failed ({request.error}) and needs your confirmation to try again.",
        payload={
            "money_retry_request_id": str(request.pk),
            "kind": kind,
            "contract_id": str(contract_id) if contract_id else None,
        },
        path="/admin/monitoring/money-retries",
        dedupe_key=f"money_retry.requested:{request.pk}",
    )
    logger.warning("money_retry.requested", extra={"kind": kind, "ref_type": ref_type, "error": request.error})
    return request


def confirm(request: MoneyRetryRequest, *, actor: Any, reason: str) -> MoneyRetryRequest:
    """An Admin confirms one more attempt. Runs the executor once; a failure opens a new request for the same ref so
    every attempt needs its own confirmation (REL-7). `actor` is the Admin user."""
    text = (reason or "").strip()
    if not c.REASON_MIN <= len(text) <= c.REASON_MAX:
        raise DomainError(
            "validation_error",
            "Some fields are invalid.",
            400,
            {"fields": {"reason": [f"{c.REASON_MIN} to {c.REASON_MAX} characters."]}},
        )
    executor = executor_for(request.kind, request.ref_type)
    if executor is None:
        raise DomainError("retry_not_supported", "This kind of money movement cannot be retried yet.", 409)
    with transaction.atomic():
        locked = MoneyRetryRequest.objects.select_for_update().get(pk=request.pk)
        if locked.status != c.RETRY_AWAITING:
            raise DomainError(
                "retry_not_open", "This retry request was already handled.", 409, {"status": locked.status}
            )
        before = _snapshot(locked)
        locked.status = c.RETRY_RETRIED
        locked.confirmed_by = getattr(actor, "pk", None)
        locked.confirmed_at = timezone.now()
        locked.confirm_reason = text
        locked.save(update_fields=["status", "confirmed_by", "confirmed_at", "confirm_reason", "updated_at"])
    # The attempt runs outside the lock: executors call the processor and manage their own transactions.
    succeeded = bool(executor(locked))
    with transaction.atomic():
        follow_up = None
        if not succeeded:
            follow_up = request_retry(
                locked.kind,
                locked.ref_type,
                locked.ref_id,
                contract_id=locked.contract_id,
                error=_latest_error(locked) or locked.error,
                auto_retried=False,
            )
        audit.record(
            actor=actor,
            action="money_retry.confirmed",
            target_type="money_retry_request",
            target_id=locked.pk,
            data={
                "before": before,
                "after": {**_snapshot(locked), "succeeded": succeeded},
                "reason": text,
                "follow_up_id": str(follow_up.pk) if follow_up else None,
            },
        )
    logger.info("money_retry.confirmed", extra={"kind": locked.kind, "succeeded": succeeded})
    return locked


def _latest_error(request: MoneyRetryRequest) -> str:
    """The error code of the attempt that just failed, when the executor stored one on its row."""
    if request.ref_type == "treasury_move":
        from crowdraise.funding.models import TreasuryMove

        move = TreasuryMove.objects.filter(pk=request.ref_id).only("last_error").first()
        return move.last_error if move else ""
    reader = _ERROR_READERS.get(request.ref_type)
    return reader(request.ref_id) if reader else ""


def cancel_open(kind: str, ref_id: UUID) -> int:
    """Close an open request whose money movement no longer applies (for example a move cancelled by an ACH return)."""
    return MoneyRetryRequest.objects.filter(kind=kind, ref_id=ref_id, status=c.RETRY_AWAITING).update(
        status=c.RETRY_CANCELLED, updated_at=timezone.now()
    )


def open_ids(kind: str) -> list[UUID]:
    """Refs with an open request of `kind` (the treasury safety net skips those)."""
    return list(MoneyRetryRequest.objects.filter(kind=kind, status=c.RETRY_AWAITING).values_list("ref_id", flat=True))
