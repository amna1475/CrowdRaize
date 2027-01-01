"""Treasury moves (FUND-F07): after a phase is paid, its amount moves from the platform balance into the contract's
financial account at the processor, so what the ledger holds is also held there (module rules 13 and 15).

Only the phase amount moves; the investor fee and processing cost stay on the platform balance. A failed move retries
once automatically after `MONEY_RETRY_DELAY_SECONDS`, then waits for an Admin (`retries`, module rule 12, REL-7).
An ACH return reverses a succeeded move (`direction="out_reversal"`) under the same rule.

Processor calls run outside any transaction and lock; the row is updated afterwards. Idempotency keys: the first move
of a phase uses `move:<phase>` (reversal `unmove:<phase>`); a definite `failed` answer switches to a new key
(`#r<n>`) so a retry is a real new attempt, while a transport error keeps the key so a retry can never move twice.
"""

import logging
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from crowdraise import payments
from crowdraise.audit import services as audit
from crowdraise.funding import constants as c
from crowdraise.funding import held as held_mod
from crowdraise.funding import retries
from crowdraise.funding.models import FundingPhase, TreasuryMove
from crowdraise.ledger.models import JournalEntry
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)

RETRY_KIND = "transfer"
REF_TYPE = "treasury_move"


# --- reads -----------------------------------------------------------------------------------------------------------


def payment_in_entry(phase: FundingPhase) -> JournalEntry | None:
    """The phase's current `payment_in` entry: the newest one no `return_reversal` has reversed yet."""
    return (
        JournalEntry.objects.filter(ref_type="funding_phase", ref_id=phase.pk, kind="payment_in")
        .exclude(reversals__kind="return_reversal")
        .order_by("-created_at")
        .first()
    )


def _sum(qs: Any) -> int:
    return int(qs.aggregate(total=Sum("amount_minor"))["total"] or 0)


def moved_minor(contract_id: UUID) -> int:
    moves = TreasuryMove.objects.filter(contract_id=contract_id, status=c.MOVE_SUCCEEDED)
    from crowdraise.funding import refunds

    moved = _sum(moves.filter(direction=c.MOVE_IN)) - _sum(moves.filter(direction=c.MOVE_OUT_REVERSAL))
    return moved - refunds.moved_back_minor(contract_id)  # FUND-F09: refunds take money back out first


def unmoved_minor(contract_id: UUID) -> int:
    return _sum(
        TreasuryMove.objects.filter(
            contract_id=contract_id, direction=c.MOVE_IN, status__in=(c.MOVE_PENDING, c.MOVE_FAILED)
        )
    )


# --- creating moves --------------------------------------------------------------------------------------------------


def _key(prefix: str, phase: FundingPhase, direction: str) -> str:
    earlier = TreasuryMove.objects.filter(phase=phase, direction=direction).count()
    return f"{prefix}:{phase.pk}" if earlier == 0 else f"{prefix}:{phase.pk}:{earlier + 1}"


def ensure_in_move(phase_id: UUID) -> TreasuryMove | None:
    """The `in` move of the phase's current payment (created when missing). None when the phase is not paid."""
    with transaction.atomic():
        phase = FundingPhase.objects.select_for_update().filter(pk=phase_id).first()
        if phase is None or phase.status != c.PAID:
            return None
        entry = payment_in_entry(phase)
        if entry is None:
            return None
        move = TreasuryMove.objects.filter(journal_entry=entry, direction=c.MOVE_IN).first()
        if move is not None:
            return move
        return TreasuryMove.objects.create(
            contract_id=phase.contract_id,
            phase=phase,
            direction=c.MOVE_IN,
            amount_minor=phase.amount_minor,
            currency=phase.currency,
            journal_entry=entry,
            idempotency_key=_key("move", phase, c.MOVE_IN),
        )


def reverse_for_return(phase: FundingPhase, payment_in: JournalEntry, reversal: JournalEntry) -> TreasuryMove | None:
    """Called inside the ACH-return transaction. A succeeded `in` move gets an `out_reversal` (run on commit); a
    pending or failed one is cancelled, with its open retry request. Returns the reversal move, if any."""
    move = TreasuryMove.objects.select_for_update().filter(journal_entry=payment_in, direction=c.MOVE_IN).first()
    if move is None:
        return None
    if move.status in (c.MOVE_PENDING, c.MOVE_FAILED):
        move.status = c.MOVE_CANCELLED
        move.save(update_fields=["status", "updated_at"])
        retries.cancel_open(RETRY_KIND, move.pk)
        _log(move)
        return None
    if move.status != c.MOVE_SUCCEEDED:
        return None
    return _create_reversal(move, reversal)


def _create_reversal(move: TreasuryMove, reversal: JournalEntry) -> TreasuryMove:
    out = TreasuryMove.objects.filter(journal_entry=reversal, direction=c.MOVE_OUT_REVERSAL).first()
    if out is None:
        out = TreasuryMove.objects.create(
            contract_id=move.contract_id,
            phase_id=move.phase_id,
            direction=c.MOVE_OUT_REVERSAL,
            amount_minor=move.amount_minor,
            currency=move.currency,
            journal_entry=reversal,
            idempotency_key=_key("unmove", move.phase, c.MOVE_OUT_REVERSAL),
        )
    enqueue(out.pk)
    return out


def enqueue(move_id: UUID, *, countdown: int | None = None) -> None:
    from crowdraise.funding.tasks import execute_treasury_move_task

    def send() -> None:
        if countdown:
            execute_treasury_move_task.apply_async(args=(str(move_id),), countdown=countdown)
        else:
            execute_treasury_move_task.delay(str(move_id))

    transaction.on_commit(send)


# --- executing -------------------------------------------------------------------------------------------------------


def _call(move: TreasuryMove) -> tuple[bool, str, str, bool]:
    """One processor call. Returns `(succeeded, provider_ref, error_code, definite)`; `definite` is False when the
    outcome is unknown (transport error), so the same key must be reused."""
    try:
        held = held_mod.require(move.contract)
        provider = payments.provider()
        if move.direction == c.MOVE_IN:
            result = provider.move_to_financial_account(
                financial_account_id=held.financial_account_id,
                amount_minor=move.amount_minor,
                currency=move.currency,
                transfer_group=held.transfer_group,
                source_ref=move.phase.provider_ref,
                idempotency_key=move.idempotency_key,
            )
        else:
            result = provider.move_from_financial_account(
                financial_account_id=held.financial_account_id,
                amount_minor=move.amount_minor,
                currency=move.currency,
                transfer_group=held.transfer_group,
                idempotency_key=move.idempotency_key,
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


def execute(move_id: UUID, *, automatic: bool = True) -> bool:
    """Run one attempt of the move. `automatic=False` is an Admin-confirmed attempt (`retries.confirm`): it runs even
    when the move is `failed` and never schedules another try. Returns True when the money moved."""
    move = TreasuryMove.objects.select_related("contract", "phase").filter(pk=move_id).first()
    if move is None or move.status in (c.MOVE_SUCCEEDED, c.MOVE_CANCELLED):
        return move is not None and move.status == c.MOVE_SUCCEEDED
    if automatic and move.status == c.MOVE_FAILED:
        # Out of automatic attempts: only make sure an Admin was asked (the request may have been lost).
        with transaction.atomic():
            _ask_admin(move)
        return False
    ok, provider_ref, code, definite = _call(move)
    with transaction.atomic():
        locked = TreasuryMove.objects.select_for_update().select_related("phase").get(pk=move.pk)
        locked.attempts += 1
        fields = ["attempts", "status", "provider_ref", "last_error", "updated_at"]
        if ok:
            cancelled_meanwhile = locked.status == c.MOVE_CANCELLED
            locked.status, locked.provider_ref, locked.last_error = c.MOVE_SUCCEEDED, provider_ref, ""
            locked.save(update_fields=fields)
            audit.record(
                actor=None,
                action="funding.move_succeeded",
                target_type="treasury_move",
                target_id=locked.pk,
                data={"direction": locked.direction, "attempts": locked.attempts, "provider_ref": provider_ref},
            )
            if cancelled_meanwhile and locked.direction == c.MOVE_IN:
                _reverse_late_move(locked)
            _log(locked)
            return True
        if locked.status in (c.MOVE_SUCCEEDED, c.MOVE_CANCELLED):
            return locked.status == c.MOVE_SUCCEEDED
        locked.last_error = code
        if provider_ref:
            locked.provider_ref = provider_ref
        if definite:
            fields.append("idempotency_key")
            locked.idempotency_key = f"{locked.idempotency_key.split('#', 1)[0]}#r{locked.attempts}"
        if automatic and locked.attempts < c.AUTO_ATTEMPTS:
            locked.status = c.MOVE_PENDING
            locked.save(update_fields=fields)
            enqueue(locked.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        else:
            locked.status = c.MOVE_FAILED
            locked.save(update_fields=fields)
            if automatic:
                _ask_admin(locked)
        _log(locked)
        return False


def _ask_admin(move: TreasuryMove) -> None:
    retries.request_retry(
        RETRY_KIND, REF_TYPE, move.pk, contract_id=move.contract_id, error=move.last_error or "failed"
    )


def _reverse_late_move(move: TreasuryMove) -> None:
    """An `in` move cancelled by an ACH return succeeded anyway: take the money back out."""
    reversal = (
        JournalEntry.objects.filter(reverses=move.journal_entry, kind="return_reversal").order_by("created_at").first()
    )
    if reversal is not None:
        _create_reversal(move, reversal)


def _log(move: TreasuryMove) -> None:
    logger.info(
        "funding.move",
        extra={
            "phase_id": str(move.phase_id),
            "direction": move.direction,
            "status": move.status,
            "attempts": move.attempts,
        },
    )


def retry_executor(request: Any) -> bool:
    """`retries` executor for kind `transfer`: one Admin-confirmed attempt of the treasury move."""
    return execute(request.ref_id, automatic=False)


def retry_amount(move_id: UUID) -> tuple[int, str] | None:
    return TreasuryMove.objects.filter(pk=move_id).values_list("amount_minor", "currency").first()


def stuck_moves() -> list[UUID]:
    """Safety net: `pending` moves untouched for 10 minutes, and `failed` ones whose Admin request went missing."""
    cutoff = timezone.now() - timedelta(minutes=c.STUCK_MOVE_MINUTES)
    asked = retries.open_ids(RETRY_KIND)
    qs = TreasuryMove.objects.filter(updated_at__lt=cutoff).filter(
        Q(status=c.MOVE_PENDING) | (Q(status=c.MOVE_FAILED) & ~Q(pk__in=asked))
    )
    return list(qs.values_list("pk", flat=True))


def retry_stuck() -> int:
    ids = stuck_moves()
    with transaction.atomic():
        for move_id in ids:
            enqueue(move_id)
    return len(ids)
