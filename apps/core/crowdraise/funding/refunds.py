"""Refunds (FUND-F09, module rules 8, 10, 12, 17): give the investor their held money back, with the platform fee on
it, never more than the held balance, and never money already released to the startup.

    refunds.refund_contract_balance(contract, "termination", idempotency_key=f"terminate:{id}:{version}")
    refunds.refund_amount(contract, 7_000_000, "admin", idempotency_key="admin:…")   # newest paid phase first
    refunds.refund_unmatched(item, actor=admin, reason="Payment for a phase that no longer exists.")

Execution of one refund (`execute`): (1) held money that already moved into the contract's financial account comes
back to the platform balance; (2) one processor refund of the charge (phase share + fee share); (3) only then the
ledger entry `refund` (held −amount, platform fees −fee share, provider clearing +total). A failure retries once after
`MONEY_RETRY_DELAY_SECONDS`, then waits for an Admin (`retries`, REL-7) and writes nothing to the ledger.
"""

import copy
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from crowdraise import events, ledger, payments
from crowdraise.audit import services as audit
from crowdraise.contracts.models import Contract
from crowdraise.funding import alerts, fees, retries
from crowdraise.funding import constants as c
from crowdraise.funding import held as held_mod
from crowdraise.funding.models import FundingPhase, HeldPayment, Refund, TreasuryMove, UnmatchedPayment
from crowdraise.notifications import notify
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.types import ProviderEvent
from crowdraise.payments.webhooks import HandlerResult
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)

RETRY_KIND = "refund"


# --- reads -----------------------------------------------------------------------------------------------------------


def _sum(qs: Any, column: str = "amount_minor") -> int:
    return int(qs.aggregate(total=Sum(column))["total"] or 0)


def reserved_minor(contract: Contract) -> int:
    """Held money promised to refunds that are not in the ledger yet (pending or waiting for an Admin)."""
    return _sum(Refund.objects.filter(contract=contract, phase__isnull=False, status__in=c.REFUND_OPEN))


def refundable_minor(contract: Contract) -> int:
    """What can still be refunded now: the held balance minus open refunds."""
    return max(0, held_mod.balance(contract) - reserved_minor(contract))


def moved_back_minor(contract_id: UUID) -> int:
    """Money taken back out of the financial account by refunds (it left the account even if the refund is open)."""
    return _sum(Refund.objects.filter(contract_id=contract_id), "moved_back_minor")


# --- allocation ------------------------------------------------------------------------------------------------------


def _phase_room(phase: FundingPhase) -> tuple[int, FundingPhase]:
    """Unrefunded phase money not yet promised to an open refund, and a phase copy that counts those open refunds
    (so the fee share of this refund is computed after them)."""
    open_refunds = Refund.objects.filter(phase=phase, status__in=c.REFUND_OPEN)
    reserved, reserved_fee = _sum(open_refunds), _sum(open_refunds, "platform_fee_refunded_minor")
    view = copy.copy(phase)
    view.refunded_minor = phase.refunded_minor + reserved
    view.fee_refunded_minor = phase.fee_refunded_minor + reserved_fee
    return phase.amount_minor - view.refunded_minor, view


def _check_reason(reason: str) -> None:
    if reason not in c.REFUND_REASONS:
        raise ValueError(f"unknown refund reason {reason!r}")


def _existing(idempotency_key: str) -> list[Refund]:
    return list(Refund.objects.filter(idempotency_key__startswith=f"{idempotency_key}:phase:").order_by("created_at"))


def refund_amount(
    contract: Contract,
    amount_minor: int,
    reason: str,
    *,
    idempotency_key: str,
    phase: FundingPhase | None = None,
    requested_by: UUID | None = None,
) -> list[Refund]:
    """Refund `amount_minor` of held money: allocated over the refundable phases newest first (or only `phase`),
    each part with its investor-fee share. A repeated `idempotency_key` returns the stored rows and does nothing.
    Raises 422 `refund_exceeds_held_balance` or `refund_unallocated` (ledger and phases disagree; admins alerted)."""
    _check_reason(reason)
    if not isinstance(amount_minor, int) or isinstance(amount_minor, bool) or amount_minor <= 0:
        raise ValueError("amount_minor must be a positive int")
    if len(idempotency_key) > 150:
        raise ValueError("idempotency_key must be at most 150 characters")
    existing = _existing(idempotency_key)
    if existing:
        return existing
    unallocated = 0
    with transaction.atomic():
        locked = Contract.objects.select_for_update().get(pk=contract.pk)
        existing = _existing(idempotency_key)
        if existing:
            return existing
        available = refundable_minor(locked)
        if amount_minor > available:
            raise DomainError(
                "refund_exceeds_held_balance",
                "The refund is larger than the money still held for this contract.",
                422,
                {"held_balance_minor": available},
            )
        if phase is not None:
            candidates = list(FundingPhase.objects.select_for_update().filter(pk=phase.pk, contract=locked))
        else:
            candidates = list(
                FundingPhase.objects.select_for_update()
                .filter(contract=locked, status__in=c.REFUNDABLE_PHASE_STATUSES)
                .exclude(provider_ref="")
                .order_by("-seq")
            )
        rows: list[Refund] = []
        remaining = amount_minor
        for item in candidates:
            room, view = _phase_room(item)
            take = min(room, remaining)
            if take <= 0:
                continue
            fee_part = fees.investor_fee_refund(view, take)
            rows.append(
                Refund.objects.create(
                    contract=locked,
                    phase=item,
                    amount_minor=take,
                    platform_fee_refunded_minor=fee_part,
                    total_refunded_minor=take + fee_part,
                    currency=item.currency,
                    reason=reason,
                    idempotency_key=f"{idempotency_key}:phase:{item.pk}",
                    requested_by=requested_by,
                )
            )
            remaining -= take
            if remaining == 0:
                break
        if remaining:
            unallocated = remaining
            transaction.set_rollback(True)
        else:
            for row in rows:
                audit.record(
                    actor=None,
                    action="funding.refund_requested",
                    target_type="refund",
                    target_id=row.pk,
                    data={
                        "contract_id": str(locked.pk),
                        "phase_seq": row.phase.seq if row.phase else None,
                        "amount_minor": row.amount_minor,
                        "fee_minor": row.platform_fee_refunded_minor,
                        "reason": reason,
                    },
                )
                _enqueue(row.pk)
    if unallocated:
        _alert_unallocated(contract, unallocated)
        raise DomainError(
            "refund_unallocated",
            "The held money could not be matched to paid phases. Our team has been told.",
            422,
            {"unallocated_minor": unallocated},
        )
    logger.info("funding.refund_requested", extra={"contract_id": str(contract.pk), "refunds": len(rows)})
    return rows


def _alert_unallocated(contract: Contract, amount: int) -> None:
    with transaction.atomic():
        alerts.notify_admins(
            "transfer.failed",
            body="A refund could not be matched to the contract's paid phases. The ledger needs a review.",
            payload={"contract_id": str(contract.pk), "code": "refund_unallocated"},
            path=f"/admin/contracts/{contract.pk}",
            dedupe_key=f"refund.unallocated:{contract.pk}:{timezone.now():%Y%m%d%H}",
        )
    logger.error("funding.refund_unallocated", extra={"contract_id": str(contract.pk)})


def refund_contract_balance(
    contract: Contract, reason: str, *, idempotency_key: str, requested_by: UUID | None = None
) -> list[Refund]:
    """Refund everything still held (released money has already left the held account, rule 10)."""
    existing = _existing(idempotency_key)
    if existing:
        return existing
    amount = refundable_minor(contract)
    if amount <= 0:
        logger.info("refund.nothing_to_refund", extra={"contract_id": str(contract.pk)})
        return []
    return refund_amount(contract, amount, reason, idempotency_key=idempotency_key, requested_by=requested_by)


def refund_late_payment(payment_event_id: UUID, contract_id: UUID, phase_id: UUID) -> list[Refund]:
    """Module rule 8: money that arrived after the contract ended is refunded at once; state never changes."""
    key = f"late:{payment_event_id}"
    existing = _existing(key)
    if existing:
        return existing
    contract = Contract.objects.filter(pk=contract_id).first()
    phase = FundingPhase.objects.filter(pk=phase_id, contract_id=contract_id).first()
    if contract is None or phase is None:
        return []
    room, _ = _phase_room(phase)
    amount = min(phase.amount_minor, room, refundable_minor(contract))
    if amount <= 0:
        # A termination refund already took this money (it allocates late payments too).
        logger.info("refund.nothing_to_refund", extra={"contract_id": str(contract.pk), "late": True})
        return []
    return refund_amount(contract, amount, "failed_funding", idempotency_key=key, phase=phase)


# --- execution -------------------------------------------------------------------------------------------------------


def _enqueue(refund_id: UUID, *, countdown: int | None = None) -> None:
    from crowdraise.funding.tasks import execute_refund_task

    def send() -> None:
        if countdown:
            execute_refund_task.apply_async(args=(str(refund_id),), countdown=countdown)
        else:
            execute_refund_task.delay(str(refund_id))

    transaction.on_commit(send)


def _key(refund: Refund, prefix: str) -> str:
    base = f"{prefix}:{refund.pk}"
    return base if refund.provider_key_version == 0 else f"{base}#r{refund.provider_key_version}"


def _held(refund: Refund) -> HeldPayment | None:
    if refund.contract_id is None:
        return None
    return HeldPayment.objects.filter(contract_id=refund.contract_id).first()


def _move_in(phase: FundingPhase) -> TreasuryMove | None:
    """The succeeded `in` move of the phase's current payment (not reversed by an ACH return)."""
    return (
        TreasuryMove.objects.filter(phase=phase, direction=c.MOVE_IN, status=c.MOVE_SUCCEEDED)
        .exclude(journal_entry__reversals__kind="return_reversal")
        .order_by("-created_at")
        .first()
    )


def _provider_step(refund: Refund) -> tuple[bool, str, str, bool]:
    """Steps 1 and 2. Returns `(succeeded, provider_ref, error_code, definite)`."""
    provider = payments.provider()
    hp = _held(refund)
    try:
        if refund.phase is not None and hp is not None and refund.moved_back_minor == 0:
            if _move_in(refund.phase) is not None:
                moved = provider.move_from_financial_account(
                    financial_account_id=hp.financial_account_id,
                    amount_minor=refund.amount_minor,
                    currency=refund.currency,
                    transfer_group=hp.transfer_group,
                    destination="platform",
                    idempotency_key=_key(refund, "refundmove"),
                )
                if moved.status != "succeeded":
                    return False, "", (moved.failure_code or "move_failed")[:50], True
                Refund.objects.filter(pk=refund.pk).update(moved_back_minor=refund.amount_minor)
                refund.moved_back_minor = refund.amount_minor
        if refund.phase is not None:
            payment_request_id = refund.phase.payment_request_ref
        else:
            assert refund.unmatched is not None  # noqa: S101 - a refund has a phase or an unmatched payment
            payment_request_id = refund.unmatched.payment_event.payment_request_id
        result = provider.refund(
            payment_request_id=payment_request_id,
            amount_minor=refund.total_refunded_minor,
            currency=refund.currency,
            source_financial_account_id=None,
            transfer_group=hp.transfer_group if hp is not None else "",
            reason=refund.reason,
            idempotency_key=_key(refund, "refund"),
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
    """Run one attempt (task `funding.execute_refund`). `automatic=False` is an Admin-confirmed attempt
    (`retries.confirm`). Returns True when the refund succeeded."""
    refund = Refund.objects.select_related("phase", "unmatched__payment_event").filter(pk=refund_id).first()
    if refund is None or refund.status == c.REFUND_SUCCEEDED:
        return refund is not None
    if automatic and refund.status == c.REFUND_FAILED:
        with transaction.atomic():
            _ask_admin(refund)
        return False
    ok, provider_ref, code, definite = _provider_step(refund)
    if ok:
        return complete(refund.pk, provider_ref)
    return _failed(refund.pk, code, definite, automatic, provider_ref)


def complete(refund_id: UUID, provider_ref: str) -> bool:
    """Step 3: the processor refunded; write the ledger and tell everyone. Idempotent."""
    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund_id)
        if refund.status == c.REFUND_SUCCEEDED:
            return True
        contract = (
            Contract.objects.select_for_update().filter(pk=refund.contract_id).first() if refund.contract_id else None
        )
        phase = FundingPhase.objects.select_for_update().filter(pk=refund.phase_id).first() if refund.phase_id else None
        entry = None
        if phase is not None and contract is not None:
            entry = _post(refund, contract)
            phase.refunded_minor += refund.amount_minor
            phase.fee_refunded_minor += refund.platform_fee_refunded_minor
            fields = ["refunded_minor", "fee_refunded_minor", "updated_at"]
            if phase.refunded_minor == phase.amount_minor:
                phase.status = c.REFUNDED
                fields.append("status")
            phase.save(update_fields=fields)
            if phase.status == c.REFUNDED:
                _cancel_unmoved(phase)
        if refund.unmatched_id is not None:
            UnmatchedPayment.objects.filter(pk=refund.unmatched_id).update(
                status=c.UNMATCHED_REFUNDED, updated_at=timezone.now()
            )
        refund.status, refund.provider_ref, refund.journal_entry, refund.last_error = (
            c.REFUND_SUCCEEDED,
            provider_ref,
            entry,
            "",
        )
        refund.save(update_fields=["status", "provider_ref", "journal_entry", "last_error", "updated_at"])
        audit.record(
            actor=None,
            action="funding.refund_succeeded",
            target_type="refund",
            target_id=refund.pk,
            data={
                "amount_minor": refund.amount_minor,
                "fee_minor": refund.platform_fee_refunded_minor,
                "journal_entry_id": str(entry.pk) if entry else None,
                "provider_ref": provider_ref,
            },
        )
        if contract is not None and phase is not None:
            _tell(refund, contract)
        events.emit(
            "refund.completed",
            {"contract_id": str(refund.contract_id) if refund.contract_id else None, "refund_id": str(refund.pk)},
            dedupe_key=f"refund.completed:{refund.pk}",
        )
        if contract is not None and contract.status in c.CLOSING_STATES:
            from crowdraise.funding import services

            services.close_if_empty(contract.pk)
    _log(refund)
    return True


def _post(refund: Refund, contract: Contract) -> Any:
    hp = HeldPayment.objects.select_related("ledger_account").get(contract=contract)
    assert hp.ledger_account is not None  # noqa: S101 - a paid phase always has a held ledger account
    lines = [(hp.ledger_account, -refund.amount_minor)]
    if refund.platform_fee_refunded_minor:
        lines.append(
            (ledger.account("platform_fees", ("platform", None), refund.currency), -refund.platform_fee_refunded_minor)
        )
    lines.append(
        (ledger.account("provider_clearing", ("platform", None), refund.currency), refund.total_refunded_minor)
    )
    return ledger.post(
        "refund",
        ("refund", refund.pk),
        lines,
        f"refund:{refund.pk}",
        contract_id=contract.pk,
        memo=f"Refund ({refund.reason})",
    )


def _cancel_unmoved(phase: FundingPhase) -> None:
    """A fully refunded phase never moves into the financial account any more."""
    for move in TreasuryMove.objects.select_for_update().filter(
        phase=phase, direction=c.MOVE_IN, status__in=(c.MOVE_PENDING, c.MOVE_FAILED)
    ):
        move.status = c.MOVE_CANCELLED
        move.save(update_fields=["status", "updated_at"])
        retries.cancel_open("transfer", move.pk)


def _tell(refund: Refund, contract: Contract) -> None:
    key = f"refund.completed:{refund.pk}"
    payload = {"contract_id": str(contract.pk), "refund_id": str(refund.pk)}
    path = f"/contracts/{contract.pk}#payments"
    notify(
        contract.investor_id,
        "refund.completed",
        body=f"{money.format(refund.total_refunded_minor, refund.currency)} was refunded to your bank account. This "
        "includes the platform fee on the refunded amount.",
        payload=payload,
        path=path,
        dedupe_key=key,
    )
    notify(
        contract.founder_id,
        "refund.completed",
        body=f"{money.format(refund.amount_minor, refund.currency)} was refunded to the investor.",
        payload=payload,
        path=path,
        dedupe_key=key,
    )


def _failed(refund_id: UUID, code: str, definite: bool, automatic: bool, provider_ref: str) -> bool:
    with transaction.atomic():
        refund = Refund.objects.select_for_update().get(pk=refund_id)
        if refund.status == c.REFUND_SUCCEEDED:
            return True
        refund.attempts += 1
        refund.last_error = code
        if provider_ref:
            refund.provider_ref = provider_ref
        if definite:
            refund.provider_key_version += 1
        fields = ["attempts", "last_error", "provider_ref", "provider_key_version", "status", "updated_at"]
        if automatic and refund.attempts < c.AUTO_ATTEMPTS:
            refund.status = c.REFUND_PENDING
            refund.save(update_fields=fields)
            _enqueue(refund.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        else:
            refund.status = c.REFUND_FAILED
            refund.save(update_fields=fields)
            if automatic:
                _ask_admin(refund)
    _log(refund)
    return False


def _ask_admin(refund: Refund) -> None:
    retries.request_retry(
        RETRY_KIND, "refund", refund.pk, contract_id=refund.contract_id, error=refund.last_error or "failed"
    )


def _log(refund: Refund) -> None:
    logger.info(
        "funding.refund", extra={"refund_id": str(refund.pk), "status": refund.status, "attempts": refund.attempts}
    )


def retry_refund(request: Any) -> bool:
    """`retries` executor for kind `refund`: one Admin-confirmed attempt."""
    return execute(request.ref_id, automatic=False)


def retry_amount(refund_id: Any) -> tuple[int, str] | None:
    return Refund.objects.filter(pk=refund_id).values_list("amount_minor", "currency").first()


# --- unmatched payments ----------------------------------------------------------------------------------------------


def refund_unmatched(item: UnmatchedPayment, *, actor: Any, reason: str) -> Refund:
    """Refund a parked payment in full from the platform balance (ADMN-F09). It never entered the ledger, so no
    ledger entry is written; the item becomes `refunded` when the processor confirms. Idempotent."""
    text = (reason or "").strip()
    if not c.REASON_MIN <= len(text) <= c.REASON_MAX:
        raise DomainError(
            "validation_error",
            "Some fields are invalid.",
            400,
            {"fields": {"reason": [f"{c.REASON_MIN} to {c.REASON_MAX} characters."]}},
        )
    key = f"unmatched:{item.pk}"
    with transaction.atomic():
        locked = UnmatchedPayment.objects.select_for_update().select_related("payment_event").get(pk=item.pk)
        refund = Refund.objects.filter(idempotency_key=key).first()
        if refund is None:
            if locked.status != c.UNMATCHED_OPEN:
                raise DomainError(
                    "unmatched_not_open", "This payment was already resolved.", 409, {"status": locked.status}
                )
            if not locked.amount_minor or not locked.payment_event.payment_request_id:
                raise DomainError("cannot_refund", "This payment carried no refundable money.", 422)
            refund = Refund.objects.create(
                contract_id=(
                    locked.contract_id
                    if locked.contract_id and Contract.objects.filter(pk=locked.contract_id).exists()
                    else None
                ),
                amount_minor=locked.amount_minor,
                total_refunded_minor=locked.amount_minor,
                currency=locked.currency or "USD",
                reason="admin",
                idempotency_key=key,
                unmatched=locked,
                requested_by=getattr(actor, "pk", None),
            )
            locked.resolved_by, locked.resolved_at, locked.resolution_note = (
                getattr(actor, "pk", None),
                timezone.now(),
                text[:500],
            )
            locked.save(update_fields=["resolved_by", "resolved_at", "resolution_note", "updated_at"])
            audit.record(
                actor=actor,
                action="funding.unmatched_refund_requested",
                target_type="unmatched_payment",
                target_id=locked.pk,
                data={"before": {"status": locked.status}, "refund_id": str(refund.pk), "reason": text},
            )
    if refund.status == c.REFUND_PENDING and refund.attempts == 0:
        execute(refund.pk)
    refund.refresh_from_db()
    return refund


# --- processor confirmations -----------------------------------------------------------------------------------------


RefundOwner = Callable[[ProviderEvent, PaymentEvent], HandlerResult | None]
_refund_owners: list[RefundOwner] = []


def register_refund_owner(fn: RefundOwner) -> None:
    """Another module that makes refunds: `fn` answers for its own provider refs and returns None for others."""
    if fn not in _refund_owners:
        _refund_owners.append(fn)


def handle_refund_event(event: ProviderEvent, record: PaymentEvent) -> HandlerResult:
    """`refund.*` webhooks: the processor confirms a refund later. A duplicate confirmation changes nothing."""
    ref = str(event.data.get("id") or event.data.get("refund_id") or "")
    refund = Refund.objects.filter(provider_ref=ref).first() if ref else None
    if refund is None:
        for owner in _refund_owners:
            if (outcome := owner(event, record)) is not None:
                return outcome
        return HandlerResult("ignored", False)
    cid, pid = refund.contract_id, refund.phase_id
    status = str(event.data.get("status") or event.type.split(".", 1)[-1])
    if refund.status == c.REFUND_SUCCEEDED:
        return HandlerResult("ignored", False, contract_id=cid, phase_id=pid)
    if status == "succeeded":
        complete(refund.pk, ref)
        return HandlerResult("refund_succeeded", True, contract_id=cid, phase_id=pid)
    if status == "failed":
        _failed(refund.pk, str(event.data.get("failure_code") or "failed")[:50], True, True, ref)
        return HandlerResult("refund_failed", True, contract_id=cid, phase_id=pid)
    return HandlerResult("ignored", False, contract_id=cid, phase_id=pid)
