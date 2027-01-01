"""Dispute outcomes for milestones and releases (MILE-F10, module rule 8, MILE-A12, A13).

`apply_outcome` is the one function ADMN calls once a decision on a `milestone` or `release` dispute is final (the
dispute is `applying`). It is idempotent by dispute: the `OutcomeApplication` row is written last, once every step
succeeded, and a finished application is returned unchanged. Every money step is keyed by the dispute, so a rerun
after a crash or a provider failure skips what already happened:

- releases go through F05 (`request_release` with `dispute_id`, a dispute-bound CNTR authorization, the founder fee);
- refunds go through FUND (`refunds.refund_amount`, key `dispute:<id>:refund`, no founder fee on refunded money);
- refunding a release whose payout was not sent takes the money back at the provider (`reverse_transfer`, key
  `dispute:<id>:reverse-transfer`; the fee with `move_to_financial_account`, key `dispute:<id>:reverse-fee`) and
  reverses the release's ledger entry (`dispute:<id>:reverse`) before FUND refunds the gross.

Provider calls run outside any transaction, so `apply_outcome` must not be called inside one. A failed provider step
is retried once automatically (`milestones.apply_outcome` task), then becomes `MoneyRetryRequest(kind=
"dispute_apply", ref_type="dispute")`, whose executor reruns `apply_outcome`; the call raises `OutcomePending`.
"""

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise import ledger
from crowdraise.audit import services as audit
from crowdraise.contracts.models import Contract
from crowdraise.disputes.models import Dispute
from crowdraise.funding import held as held_mod
from crowdraise.funding import refunds, retries
from crowdraise.funding.models import Refund
from crowdraise.ledger.models import JournalEntry
from crowdraise.milestones import constants as c
from crowdraise.milestones import releases, reminders
from crowdraise.milestones.models import Milestone, MilestoneExtension, OutcomeApplication, Payout, Release
from crowdraise.payments.services import provider
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)

SUBJECTS = (c.SUBJECT_MILESTONE, c.SUBJECT_RELEASE)


class OutcomePending(DomainError):
    """A money step failed at the provider; it is retried (automatically once, then after Admin confirmation)."""

    def __init__(self, step: str, error: str) -> None:
        super().__init__(
            "outcome_pending",
            "A money step failed and will be retried.",
            503,
            {"step": step, "error": error},
        )


def _unsupported() -> DomainError:
    return DomainError("outcome_not_supported", "This outcome can't be applied to this dispute.", 422)


def _mismatch() -> DomainError:
    return DomainError("dispute_subject_mismatch", "The dispute is not about this milestone.", 422)


def _amount(amounts: dict[str, Any] | None, key: str, *, required: bool) -> int | None:
    value = (amounts or {}).get(key)
    if value is None and not required:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise DomainError(
            "validation_error", "Some fields are invalid.", 400, {"fields": {key: ["Enter a positive amount."]}}
        )
    return value


def _user_id(actor: Any) -> UUID | None:
    return releases._actor(actor).user_id


# --- entry point -----------------------------------------------------------------------------------------------------


def apply_outcome(
    milestone: Milestone,
    outcome: str,
    amounts: dict[str, Any] | None,
    dispute: Dispute,
    actor: Any = None,
    *,
    automatic: bool = True,
) -> OutcomeApplication:
    """Carry out the decision on a `milestone` or `release` dispute (for a release dispute pass its milestone)."""
    done = OutcomeApplication.objects.filter(dispute_id=dispute.pk).first()
    if done is not None:
        return done
    dispute = Dispute.objects.get(pk=dispute.pk)
    if dispute.status != "applying":
        raise DomainError("dispute_not_applying", "The decision on this dispute is not being applied.", 409)
    if dispute.subject_type not in SUBJECTS or outcome not in c.OUTCOMES:
        raise _unsupported()
    milestone = Milestone.objects.get(pk=milestone.pk)
    if dispute.contract_id != milestone.contract_id:
        raise _mismatch()
    release: Release | None = None
    if dispute.subject_type == c.SUBJECT_MILESTONE:
        if dispute.subject_id != milestone.pk:
            raise _mismatch()
    else:
        if outcome in c.MILESTONE_ONLY_OUTCOMES:
            raise _unsupported()
        release = Release.objects.filter(pk=dispute.subject_id, milestone=milestone).first()
        if release is None:
            raise _mismatch()
    steps: dict[tuple[str, str], Callable[[], dict[str, Any]]] = {
        (c.SUBJECT_MILESTONE, c.OUTCOME_FULL_RELEASE): lambda: _release(milestone, dispute, actor, None),
        (c.SUBJECT_MILESTONE, c.OUTCOME_PARTIAL_RELEASE): lambda: _release(
            milestone, dispute, actor, _amount(amounts, "release_minor", required=True)
        ),
        (c.SUBJECT_MILESTONE, c.OUTCOME_REFUND): lambda: _refund_rest(milestone, dispute, actor, amounts),
        (c.SUBJECT_MILESTONE, c.OUTCOME_EXTENSION): lambda: _extend(milestone, dispute, actor),
        (c.SUBJECT_RELEASE, c.OUTCOME_REFUND): lambda: _refund_release(release, dispute, actor, automatic),  # type: ignore[arg-type]
    }
    step = steps.get((dispute.subject_type, outcome))
    result = step() if step is not None else {}
    with transaction.atomic():
        application, created = OutcomeApplication.objects.get_or_create(
            dispute_id=dispute.pk,
            defaults={
                "milestone": milestone,
                "release": release,
                "outcome": outcome,
                "result": result,
                "applied_by_id": _user_id(actor),
            },
        )
        if created:
            audit.record(
                actor=releases._audit_actor(releases._actor(actor)),
                action="milestone.outcome_applied",
                target_type="milestone",
                target_id=milestone.pk,
                data={"dispute_id": str(dispute.pk), "outcome": outcome, "amounts": dict(amounts or {})},
            )
            if release is not None and outcome in (c.OUTCOME_FULL_RELEASE, c.OUTCOME_CONTINUE):
                _let_payout_go(release)
    logger.info("milestones.outcome_applied", extra={"dispute_id": str(dispute.pk), "outcome": outcome})
    return application


# --- milestone subject ------------------------------------------------------------------------------------------------


def _release(milestone: Milestone, dispute: Dispute, actor: Any, amount: int | None) -> dict[str, Any]:
    """A dispute-bound release: the whole unreleased rest, or `amount` (partial: 0 < amount < rest)."""
    existing = Release.objects.filter(milestone=milestone, dispute_id=dispute.pk).first()
    if existing is None and amount is not None and amount >= milestone.unreleased_minor:
        raise DomainError(
            "invalid_amount",
            "A partial release must be less than what is still attached to the milestone.",
            422,
            {"unreleased_minor": milestone.unreleased_minor},
        )
    release = releases.request_release(milestone, actor=actor, dispute_id=dispute.pk, amount_minor=amount)
    if release.status == c.RELEASE_PENDING:
        raise DomainError(
            "release_waiting",
            "The release can't be posted yet.",
            409,
            {"release_id": str(release.pk), "waiting_reason": release.waiting_reason},
        )
    return {
        "release_id": str(release.pk),
        "gross_minor": release.gross_minor,
        "fee_minor": release.fee_minor,
        "net_minor": release.net_minor,
    }


def _refund_key(dispute: Dispute) -> str:
    return f"dispute:{dispute.pk}:refund"


def _refunded(key: str) -> list[Refund]:
    return list(Refund.objects.filter(idempotency_key__startswith=f"{key}:phase:"))


def _refund_rest(milestone: Milestone, dispute: Dispute, actor: Any, amounts: dict[str, Any] | None) -> dict[str, Any]:
    """FUND refunds `refund_minor` (default: everything still attached to the milestone) to the investor."""
    key = _refund_key(dispute)
    with transaction.atomic():
        contract = Contract.objects.select_for_update().get(pk=milestone.contract_id)
        locked = Milestone.objects.select_for_update().get(pk=milestone.pk)
        rows = _refunded(key)
        if not rows:
            amount = _amount(amounts, "refund_minor", required=False) or locked.unreleased_minor
            if not 0 < amount <= locked.unreleased_minor:
                raise DomainError(
                    "invalid_amount",
                    "The refund is larger than what is still attached to the milestone.",
                    422,
                    {"unreleased_minor": locked.unreleased_minor},
                )
            rows = refunds.refund_amount(
                contract, amount, c.DISPUTE_REFUND_REASON, idempotency_key=key, requested_by=_user_id(actor)
            )
            locked.refunded_amount_minor += amount
            locked.settle_status()
            locked.save(update_fields=["refunded_amount_minor", "status", "updated_at"])
    return {"refunded_minor": sum(r.amount_minor for r in rows), "refund_ids": sorted(str(r.pk) for r in rows)}


def _extend(milestone: Milestone, dispute: Dispute, actor: Any) -> dict[str, Any]:
    with transaction.atomic():
        locked = Milestone.objects.select_for_update().get(pk=milestone.pk)
        row = MilestoneExtension.objects.filter(milestone=locked, dispute_id=dispute.pk).first()
        if row is None:
            if dispute.new_due_at is None or dispute.new_due_at <= timezone.now():
                raise DomainError(
                    "validation_error",
                    "Some fields are invalid.",
                    400,
                    {"fields": {"new_due_at": ["Enter a due date in the future."]}},
                )
            row = MilestoneExtension.objects.create(
                milestone=locked,
                old_due_at=locked.due_at,
                new_due_at=dispute.new_due_at,
                dispute_id=dispute.pk,
                created_by_id=_user_id(actor),
            )
            locked.due_at = dispute.new_due_at
            fields = ["due_at", "status", "updated_at", *reminders.reset_for_new_due(locked)]
            if locked.status in (c.REJECTED, c.ESCALATED):
                locked.status = c.PENDING
            locked.save(update_fields=fields)
    return {"old_due_at": row.old_due_at.isoformat(), "new_due_at": row.new_due_at.isoformat()}


# --- release subject -------------------------------------------------------------------------------------------------


def _let_payout_go(release: Release) -> None:
    """After `full_release`/`continue` the blocker no longer holds the payout: send it (or finish the transfer)."""
    from crowdraise.milestones import payouts

    payout = Payout.objects.filter(release=release, status=c.PAYOUT_PENDING).first()
    if payout is not None:
        payouts.enqueue_send(payout.pk)
    elif release.status in (c.RELEASE_POSTED, c.RELEASE_FAILED):
        releases.enqueue_execute(release.pk)


def _refund_release(release: Release, dispute: Dispute, actor: Any, automatic: bool) -> dict[str, Any]:
    """Take back a release whose payout was not sent and refund its gross to the investor (MILE-A12)."""
    with transaction.atomic():
        Contract.objects.select_for_update().get(pk=release.contract_id)
        locked = Release.objects.select_for_update().get(pk=release.pk)
        payout = Payout.objects.select_for_update().filter(release=locked).first()
        if locked.status == c.RELEASE_PAID_OUT or (
            payout is not None and payout.status in (c.PAYOUT_SENT, c.PAYOUT_PAID)
        ):
            raise DomainError(
                "release_already_paid_out", "This release was already paid out to the founder's bank.", 422
            )
        # Stop F05 here: `execute` and `payouts.send` act only on posted/failed releases and pending payouts.
        if locked.status in (c.RELEASE_POSTED, c.RELEASE_FAILED, c.RELEASE_TRANSFERRED):
            locked.status = c.RELEASE_REVERSED
            locked.save(update_fields=["status", "updated_at"])
        if payout is not None and payout.status in (c.PAYOUT_PENDING, c.PAYOUT_FAILED):
            payout.status = c.PAYOUT_REVERSED
            payout.save(update_fields=["status", "updated_at"])
    held = held_mod.require(locked.contract)
    if locked.transfer_ref:
        _provider_step(
            locked,
            dispute,
            "reverse_transfer",
            automatic,
            lambda: provider().reverse_transfer(
                transfer_id=locked.transfer_ref,
                amount_minor=locked.net_minor,
                to_financial_account_id=held.financial_account_id,
                idempotency_key=f"dispute:{dispute.pk}:reverse-transfer",
            ),
        )
    if locked.fee_move_ref:
        _provider_step(
            locked,
            dispute,
            "reverse_fee",
            automatic,
            lambda: provider().move_to_financial_account(
                financial_account_id=held.financial_account_id,
                amount_minor=locked.fee_minor,
                currency=locked.currency,
                transfer_group=held.transfer_group,
                source_ref=locked.fee_move_ref,
                idempotency_key=f"dispute:{dispute.pk}:reverse-fee",
            ),
        )
    with transaction.atomic():
        Contract.objects.select_for_update().get(pk=locked.contract_id)
        milestone = Milestone.objects.select_for_update().get(pk=locked.milestone_id)
        row = Release.objects.select_for_update().get(pk=locked.pk)
        entry = row.journal_entry
        if entry is not None and not JournalEntry.objects.filter(reverses=entry).exists():
            ledger.reverse(entry, idempotency_key=f"dispute:{dispute.pk}:reverse", reason="dispute_refund")
            milestone.released_amount_minor -= row.gross_minor
            milestone.refunded_amount_minor += row.gross_minor
            milestone.settle_status()
            milestone.save(update_fields=["released_amount_minor", "refunded_amount_minor", "status", "updated_at"])
            row.attempts = 0
            row.last_error = ""
            row.save(update_fields=["attempts", "last_error", "updated_at"])
            retries.cancel_open(c.DISPUTE_RETRY_KIND, dispute.pk)
    rows = refunds.refund_amount(
        locked.contract,
        locked.gross_minor,
        c.DISPUTE_REFUND_REASON,
        idempotency_key=_refund_key(dispute),
        requested_by=_user_id(actor),
    )
    return {
        "release_id": str(locked.pk),
        "reversed_gross_minor": locked.gross_minor,
        "refunded_minor": sum(r.amount_minor for r in rows),
        "refund_ids": sorted(str(r.pk) for r in rows),
    }


def _provider_step(release: Release, dispute: Dispute, step: str, automatic: bool, call: Callable[[], Any]) -> str:
    ok, ref, code, _definite = releases._call(call)
    if ok:
        return ref
    with transaction.atomic():
        locked = Release.objects.select_for_update().get(pk=release.pk)
        locked.attempts += 1
        locked.last_error = f"dispute_{step}:{code}"[:200]
        locked.save(update_fields=["attempts", "last_error", "updated_at"])
        if automatic and locked.attempts < c.AUTO_ATTEMPTS:
            _enqueue_apply(dispute.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        elif automatic:
            retries.request_retry(
                c.DISPUTE_RETRY_KIND,
                c.REF_DISPUTE,
                dispute.pk,
                contract_id=locked.contract_id,
                error=locked.last_error,
            )
    logger.warning(
        "milestones.outcome_step_failed",
        extra={"dispute_id": str(dispute.pk), "step": step, "error": code, "attempts": locked.attempts},
    )
    raise OutcomePending(step, code)


# --- retries ---------------------------------------------------------------------------------------------------------


def _enqueue_apply(dispute_id: UUID, *, countdown: int) -> None:
    from crowdraise.milestones.tasks import apply_outcome_task

    transaction.on_commit(lambda: apply_outcome_task.apply_async(args=(str(dispute_id),), countdown=countdown))


def milestone_of(dispute: Dispute) -> Milestone | None:
    if dispute.subject_type == c.SUBJECT_MILESTONE:
        return Milestone.objects.filter(pk=dispute.subject_id).first()
    release = Release.objects.select_related("milestone").filter(pk=dispute.subject_id).first()
    return release.milestone if release is not None else None


def rerun(dispute_id: UUID, *, automatic: bool) -> bool:
    """Apply the dispute's stored decision again (finished steps are skipped). True when it is fully applied."""
    dispute = Dispute.objects.filter(pk=dispute_id).first()
    milestone = milestone_of(dispute) if dispute is not None else None
    if dispute is None or milestone is None:
        logger.error("milestones.outcome_rerun_unknown", extra={"dispute_id": str(dispute_id)})
        return False
    try:
        apply_outcome(milestone, dispute.outcome, dispute.outcome_amounts, dispute, automatic=automatic)
    except DomainError as exc:
        logger.warning("milestones.outcome_rerun_failed", extra={"dispute_id": str(dispute_id), "error": exc.code})
        return False
    return True


def retry_amount(dispute_id: UUID) -> tuple[int, str] | None:
    """Only refunding a disputed release opens a request (`_provider_step`): its gross goes back to the investor."""
    release_id = Dispute.objects.filter(pk=dispute_id).values_list("subject_id", flat=True).first()
    if release_id is None:
        return None
    return Release.objects.filter(pk=release_id).values_list("gross_minor", "currency").first()


def retry_executor(request: Any) -> bool:
    """`retries` executor for kind `dispute_apply`: one Admin-confirmed rerun of `apply_outcome`."""
    return rerun(request.ref_id, automatic=False)
