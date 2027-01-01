"""Milestone releases (MILE-F05, FR8.1.1, SEC-4, module rules 4 and 10, A-19, A-23).

Ledger first, provider after:
- `post_release` is one DB transaction, contract row first. It issues **and** consumes a CNTR release authorization,
  posts the `release` ledger entry with the 1% founder fee and records `milestone_approved` on the contract.
- `execute` then moves the money at the provider outside any transaction: (1) net to the founder's connected account,
  (2) the fee from the contract's financial account to the platform (MILE-A5), (3) the payout (`payouts.send`).
  Each step is recorded on the row in its own short transaction and is safe to rerun.

Provider keys: `release-transfer:<id>` and `release-fee:<id>`; a definite `failed` answer bumps `key_version`
(`#r<n>`) so a retry is a real new attempt, a transport error keeps the key so a retry can never move twice. One
automatic retry after `MONEY_RETRY_DELAY_SECONDS`, then `MoneyRetryRequest(kind="payout")` (MILE-A7).

Waiting reasons are normal states the sweep (`process_pending`) resolves: `funds_not_moved` (MILE-A6),
`not_authorized:<reasons>`, registered release blockers (F11's change hold, MILE-A9), `no_active_payout_account`.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from crowdraise import contracts, events, ledger
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.contracts.transitions import Actor
from crowdraise.funding import fees, retries
from crowdraise.funding import held as held_mod
from crowdraise.milestones import constants as c
from crowdraise.milestones.models import Milestone, Payout, PayoutAccount, Release
from crowdraise.notifications import notify
from crowdraise.payments.services import provider
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)

SYSTEM_ACTOR = Actor.system("milestones")

# F11 registers the payout-account change hold here (MILE-A9): fn(release, contract) -> reason or None.
ReleaseBlocker = Callable[[Release, Contract], str | None]
_release_blockers: list[ReleaseBlocker] = []


def register_release_blocker(fn: ReleaseBlocker) -> None:
    if fn not in _release_blockers:
        _release_blockers.append(fn)


def _actor(actor: Any) -> Actor:
    if isinstance(actor, Actor):
        return actor
    if isinstance(actor, User):
        return Actor.user(actor)
    return SYSTEM_ACTOR


def _audit_actor(actor: Actor) -> User | None:
    return User.objects.filter(pk=actor.user_id).first() if actor.user_id else None


# --- requesting and posting ------------------------------------------------------------------------------------------


def request_release(
    milestone: Milestone, *, actor: Any = None, dispute_id: UUID | None = None, amount_minor: int | None = None
) -> Release:
    """Create the milestone's release (or find the existing one) and try to post it. Exactly once per milestone (and
    per dispute for F10's dispute-bound releases): the partial unique index makes concurrent callers share one row."""
    existing = _existing(milestone.pk, dispute_id)
    if existing is None:
        contract = Contract.objects.get(pk=milestone.contract_id)
        gross = amount_minor if amount_minor is not None else milestone.unreleased_minor
        if gross <= 0:
            raise DomainError("nothing_to_release", "This milestone has nothing left to release.", 409)
        fee = fees.founder_fee(gross, contract)
        try:
            with transaction.atomic():
                existing = Release.objects.create(
                    contract=contract,
                    milestone=milestone,
                    dispute_id=dispute_id,
                    gross_minor=gross,
                    fee_minor=fee,
                    net_minor=gross - fee,
                    currency=milestone.currency,
                )
        except IntegrityError:
            existing = _existing(milestone.pk, dispute_id)
            if existing is None:
                raise
    return post_release(existing.pk, actor=actor)


def _existing(milestone_id: UUID, dispute_id: UUID | None) -> Release | None:
    qs = Release.objects.filter(milestone_id=milestone_id)
    qs = qs.filter(dispute_id=dispute_id) if dispute_id is not None else qs.filter(dispute_id__isnull=True)
    return qs.first()


def _blocker(release: Release, contract: Contract) -> str | None:
    for fn in _release_blockers:
        reason = fn(release, contract)
        if reason:
            return reason
    if held_mod.releasable_minor(contract) < release.gross_minor:
        return c.WAIT_FUNDS_NOT_MOVED
    return None


def _wait(release: Release, reason: str) -> Release:
    if release.waiting_reason != reason:
        release.waiting_reason = reason[:200]
        release.save(update_fields=["waiting_reason", "updated_at"])
    return release


def post_release(release_id: UUID, *, actor: Any = None) -> Release:
    """Post a `pending` release: authorization issued and consumed, ledger entry, milestone and contract updated, all
    in one transaction. A blocker or a refused authorization leaves it `pending` with `waiting_reason`."""
    who = _actor(actor)
    with transaction.atomic():
        # Lock order shared by MILE: contract, then milestone, then the release.
        contract = Contract.objects.select_for_update(of=("self",)).filter(releases__pk=release_id).first()
        if contract is None:
            raise DomainError("not_found", "Not found.", 404)
        release = Release.objects.select_for_update().get(pk=release_id)
        milestone = Milestone.objects.select_for_update().get(pk=release.milestone_id)
        if release.status != c.RELEASE_PENDING:
            return release
        if release.dispute_id is None and contract.status in cc.TERMINAL:
            release.status = c.RELEASE_FAILED
            release.last_error = f"contract_{contract.status.lower()}"
            release.save(update_fields=["status", "last_error", "updated_at"])
            logger.warning("milestones.release_contract_ended", extra={"release_id": str(release.pk)})
            return release
        reason = _blocker(release, contract)
        if reason:
            return _wait(release, reason)
        try:
            with transaction.atomic():
                issued = contracts.issue_release_authorization(
                    contract.pk, milestone.pk, release.gross_minor, actor=who, dispute_id=release.dispute_id
                )
                contracts.consume_release_authorization(
                    contract.pk,
                    milestone.pk,
                    release.gross_minor,
                    issued.token,
                    actor=who,
                    dispute_id=release.dispute_id,
                )
        except contracts.ReleaseNotAuthorized as exc:
            reasons = ",".join((exc.details or {}).get("reasons", []))
            logger.warning(
                "milestones.release_not_authorized", extra={"release_id": str(release.pk), "reasons": reasons}
            )
            return _wait(release, f"{c.WAIT_NOT_AUTHORIZED}:{reasons}")
        entry = _post_ledger(release, contract, milestone)
        milestone.released_amount_minor += release.gross_minor
        milestone.settle_status()
        milestone.save(update_fields=["released_amount_minor", "status", "updated_at"])
        if release.dispute_id is None:
            contracts.transition(
                contract.pk,
                "milestone_approved",
                actor=who,
                payload={"milestone_id": str(milestone.pk), "release_id": str(release.pk)},
            )
        release.status = c.RELEASE_POSTED
        release.authorization_id = issued.id
        release.journal_entry = entry
        release.waiting_reason = ""
        release.save(update_fields=["status", "authorization_id", "journal_entry", "waiting_reason", "updated_at"])
        _announce_posted(release, contract, milestone, who)
        enqueue_execute(release.pk)
    logger.info("milestones.release_posted", extra={"release_id": str(release.pk), "gross_minor": release.gross_minor})
    return release


def _post_ledger(release: Release, contract: Contract, milestone: Milestone) -> Any:
    held = held_mod.require(contract)
    assert held.ledger_account is not None  # noqa: S101 - a funded contract always has its held ledger account
    currency = release.currency
    lines = [
        (held.ledger_account, -release.gross_minor),
        (ledger.account("founder_payable", ("user", contract.founder_id), currency), release.net_minor),
    ]
    if release.fee_minor:
        lines.append((ledger.account("platform_fees", ("platform", None), currency), release.fee_minor))
    return ledger.post(
        "release",
        ("release", release.pk),
        lines,
        f"release:{release.pk}",
        contract_id=contract.pk,
        memo=f"Milestone {milestone.seq} release",
    )


def _announce_posted(release: Release, contract: Contract, milestone: Milestone, who: Actor) -> None:
    data = {
        "release_id": str(release.pk),
        "milestone_id": str(milestone.pk),
        "gross": release.gross_minor,
        "fee": release.fee_minor,
        "net": release.net_minor,
    }
    audit.record(
        actor=_audit_actor(who), action="release.posted", target_type="release", target_id=release.pk, data=data
    )
    events.emit(
        "release.completed",
        {
            "contract_id": str(contract.pk),
            "milestone_id": str(milestone.pk),
            "release_id": str(release.pk),
            "gross_minor": release.gross_minor,
            "fee_minor": release.fee_minor,
            "net_minor": release.net_minor,
        },
        dedupe_key=f"release.completed:{release.pk}",
    )
    payload = {"contract_id": str(contract.pk), "milestone_id": str(milestone.pk), "release_id": str(release.pk)}
    path = f"/contracts/{contract.pk}?tab=milestones"
    amount = _usd(release.gross_minor)
    notify(
        contract.founder_id,
        "release.completed",
        body=f"Milestone {milestone.seq}, {milestone.title}, was released: {amount}, of which "
        f"{_usd(release.net_minor)} comes to you after the {_usd(release.fee_minor)} platform fee.",
        payload=payload,
        path=path,
        dedupe_key=f"release.completed:{release.pk}:{contract.founder_id}",
    )
    notify(
        contract.investor_id,
        "release.completed",
        body=f"Milestone {milestone.seq}, {milestone.title}, was released to the founder: {amount}.",
        payload=payload,
        path=path,
        dedupe_key=f"release.completed:{release.pk}:{contract.investor_id}",
    )


def _usd(minor: int) -> str:
    return f"${minor / 100:,.2f}"


# --- provider steps --------------------------------------------------------------------------------------------------


def enqueue_execute(release_id: UUID, *, countdown: int | None = None) -> None:
    from crowdraise.milestones.tasks import execute_release_task

    def send() -> None:
        if countdown:
            execute_release_task.apply_async(args=(str(release_id),), countdown=countdown)
        else:
            execute_release_task.delay(str(release_id))

    transaction.on_commit(send)


def _call(fn: Callable[[], Any]) -> tuple[bool, str, str, bool]:
    """One provider call. Returns `(succeeded, ref, error_code, definite)`; `definite` is False for a transport error,
    whose outcome is unknown, so the same key must be reused."""
    try:
        result = fn()
    except ProviderUnavailable:
        return False, "", "provider_unavailable", False
    except ProviderError as exc:
        return False, "", (str(exc) or "provider_error")[:50], False
    except DomainError as exc:
        return False, "", exc.code[:50], True
    if result.status == "succeeded":
        return True, result.id, "", True
    return False, result.id, (result.failure_code or "failed")[:50], True


def active_account(user_id: UUID) -> PayoutAccount | None:
    return PayoutAccount.objects.filter(user_id=user_id, status=c.PAYOUT_ACTIVE).first()


def execute(release_id: UUID, *, automatic: bool = True) -> bool:
    """Run the provider steps still due for a posted release. `automatic=False` is an Admin-confirmed attempt
    (`retries.confirm`): it also runs a `failed` release and never schedules another try. True when the net reached
    the founder's connected account and the fee left the financial account (the payout then runs on its own)."""
    release = Release.objects.select_related("contract").filter(pk=release_id).first()
    if release is None:
        return False
    if release.status in (c.RELEASE_TRANSFERRED, c.RELEASE_PAID_OUT):
        _ensure_payout(release)
        return True
    if release.status == c.RELEASE_FAILED and automatic:
        with transaction.atomic():
            _ask_admin(release)  # the request may have been lost
        return False
    if release.status not in (c.RELEASE_POSTED, c.RELEASE_FAILED):
        return False
    account = active_account(release.contract.founder_id)
    if account is None:
        with transaction.atomic():
            locked = Release.objects.select_for_update().get(pk=release.pk)
            if locked.status == c.RELEASE_POSTED:
                _wait(locked, c.WAIT_NO_ACTIVE_PAYOUT_ACCOUNT)
        return False
    held = held_mod.require(release.contract)
    if not release.transfer_ref:
        ok = _step(
            release,
            c.REF_RELEASE_TRANSFER,
            automatic,
            lambda: provider().transfer_to_connected_account(
                from_financial_account_id=held.financial_account_id,
                connected_account_id=account.provider_account_id,
                amount_minor=release.net_minor,
                currency=release.currency,
                transfer_group=held.transfer_group,
                idempotency_key=release.provider_key("release-transfer"),
            ),
        )
        if not ok:
            return False
        release.refresh_from_db()
    if release.fee_minor and not release.fee_move_ref:
        ok = _step(
            release,
            c.REF_RELEASE_FEE_MOVE,
            automatic,
            lambda: provider().move_from_financial_account(
                financial_account_id=held.financial_account_id,
                amount_minor=release.fee_minor,
                currency=release.currency,
                transfer_group=held.transfer_group,
                destination="platform",
                idempotency_key=release.provider_key("release-fee"),
            ),
        )
        if not ok:
            return False
        release.refresh_from_db()
    with transaction.atomic():
        locked = Release.objects.select_for_update().get(pk=release.pk)
        if locked.status in (c.RELEASE_POSTED, c.RELEASE_FAILED):
            locked.status = c.RELEASE_TRANSFERRED
            locked.attempts = 0
            locked.last_error = ""
            locked.waiting_reason = ""
            locked.save(update_fields=["status", "attempts", "last_error", "waiting_reason", "updated_at"])
            audit.record(
                actor=None,
                action="release.transferred",
                target_type="release",
                target_id=locked.pk,
                data={"transfer_ref": locked.transfer_ref, "fee_move_ref": locked.fee_move_ref},
            )
            retries.cancel_open(c.RETRY_KIND, locked.pk)
    _ensure_payout(locked)
    return True


def _step(release: Release, ref_type: str, automatic: bool, call: Callable[[], Any]) -> bool:
    ok, ref, code, definite = _call(call)
    field = "transfer_ref" if ref_type == c.REF_RELEASE_TRANSFER else "fee_move_ref"
    with transaction.atomic():
        locked = Release.objects.select_for_update().get(pk=release.pk)
        if ok:
            setattr(locked, field, ref)
            locked.attempts = 0
            locked.last_error = ""
            locked.waiting_reason = ""
            locked.save(update_fields=[field, "attempts", "last_error", "waiting_reason", "updated_at"])
            logger.info("milestones.release_step", extra={"release_id": str(locked.pk), "step": ref_type})
            return True
        locked.attempts += 1
        locked.last_error = f"{ref_type}:{code}"[:200]
        fields = ["attempts", "last_error", "status", "updated_at"]
        if definite:
            locked.key_version += 1
            fields.append("key_version")
        if automatic and locked.attempts < c.AUTO_ATTEMPTS:
            locked.save(update_fields=fields)
            enqueue_execute(locked.pk, countdown=settings.MONEY_RETRY_DELAY_SECONDS)
        else:
            locked.status = c.RELEASE_FAILED
            locked.save(update_fields=fields)
            if automatic:
                _ask_admin(locked, ref_type)
        logger.warning(
            "milestones.release_step_failed",
            extra={"release_id": str(locked.pk), "step": ref_type, "error": code, "attempts": locked.attempts},
        )
        return False


def _ask_admin(release: Release, ref_type: str | None = None) -> None:
    if ref_type is None:
        ref_type = c.REF_RELEASE_TRANSFER if not release.transfer_ref else c.REF_RELEASE_FEE_MOVE
    retries.request_retry(
        c.RETRY_KIND,
        ref_type,
        release.pk,
        contract_id=release.contract_id,
        error=release.last_error or "failed",
    )


def _ensure_payout(release: Release) -> None:
    from crowdraise.milestones import payouts

    payout = payouts.ensure_for_release(release)
    if payout is not None and payout.status == c.PAYOUT_PENDING and not payout.attempts:
        payouts.send(payout.pk)


# --- resuming --------------------------------------------------------------------------------------------------------


def resume_founder(user_id: UUID) -> None:
    """Something that blocked this founder's money cleared (account activated, account reinstated): try again."""
    from crowdraise.milestones import payouts

    with transaction.atomic():
        for release_id in Release.objects.filter(contract__founder_id=user_id, status=c.RELEASE_POSTED).values_list(
            "pk", flat=True
        ):
            enqueue_execute(release_id)
        for payout_id in Payout.objects.filter(recipient_id=user_id, status=c.PAYOUT_PENDING).values_list(
            "pk", flat=True
        ):
            payouts.enqueue_send(payout_id)


def process_pending(now: Any = None) -> dict[str, int]:
    """The 15-minute sweep: post waiting releases, run posted ones whose wait may have cleared, send waiting payouts.
    Rows in the middle of an automatic retry (attempts > 0, touched recently) are left to their scheduled try."""
    from crowdraise.milestones import holds, payouts

    now = now or timezone.now()
    stale = now - timedelta(minutes=c.STUCK_MINUTES)
    counts = {"posted": 0, "executed": 0, "sent": 0, "holds_ended": holds.notify_ended(now)}
    for release_id in Release.objects.filter(status=c.RELEASE_PENDING).values_list("pk", flat=True):
        try:
            if post_release(release_id).status == c.RELEASE_POSTED:
                counts["posted"] += 1
        except DomainError:
            logger.exception("milestones.sweep_post_failed", extra={"release_id": str(release_id)})
    due = Release.objects.filter(status=c.RELEASE_POSTED).filter(
        ~Q(waiting_reason="") | Q(attempts=0) | Q(updated_at__lt=stale)
    )
    for release_id in due.values_list("pk", flat=True):
        if execute(release_id):
            counts["executed"] += 1
    waiting = Payout.objects.filter(status=c.PAYOUT_PENDING).filter(
        ~Q(waiting_reason="") | Q(attempts=0) | Q(updated_at__lt=stale)
    )
    for payout_id in waiting.values_list("pk", flat=True):
        if payouts.send(payout_id):
            counts["sent"] += 1
    return counts


# --- retries ---------------------------------------------------------------------------------------------------------


def transfer_amount(release_id: UUID) -> tuple[int, str] | None:
    return Release.objects.filter(pk=release_id).values_list("net_minor", "currency").first()


def fee_amount(release_id: UUID) -> tuple[int, str] | None:
    return Release.objects.filter(pk=release_id).values_list("fee_minor", "currency").first()


def retry_executor(request: Any) -> bool:
    """`retries` executor for kind `payout` (MILE-A7): one Admin-confirmed attempt, dispatched on `ref_type`."""
    from crowdraise.milestones import payouts

    if request.ref_type in (c.REF_RELEASE_TRANSFER, c.REF_RELEASE_FEE_MOVE):
        return execute(request.ref_id, automatic=False)
    if request.ref_type == c.REF_PAYOUT:
        return payouts.send(request.ref_id, automatic=False)
    logger.error("milestones.unknown_retry_ref", extra={"ref_type": request.ref_type})
    return False
