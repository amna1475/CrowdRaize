"""Daily reconciliation (DIST-F07, spec §8 M8.9, module rule 9): what the ledger says is at the payment provider
against what the provider reports. It never changes the ledger or moves money.

Both expected values include steps in progress, because FUND, MILE and DIST may post the ledger before (or after) the
provider call. Signs are the ledger's: positive = debit.
"""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from crowdraise import events, ledger
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import DistributionAllocation, ReconciliationRun
from crowdraise.funding import alerts
from crowdraise.funding import constants as fc
from crowdraise.funding.models import HeldPayment, Refund, TreasuryMove, UnmatchedPayment
from crowdraise.ledger.models import JournalEntry, Posting
from crowdraise.milestones import constants as mc
from crowdraise.milestones.models import Payout, Release
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.services import provider
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError, ProviderUnavailable

logger = logging.getLogger(__name__)


def _sum(queryset: Any, field: str = "amount_minor") -> int:
    return int(queryset.aggregate(total=Sum(field))["total"] or 0)


def _recent(queryset: Any, cutoff: datetime, field: str = "updated_at") -> bool:
    return bool(queryset.filter(**{f"{field}__gt": cutoff}).exists())


def _live_releases() -> Any:
    """Posted releases whose ledger entry has not been reversed."""
    return Release.objects.filter(journal_entry__isnull=False, journal_entry__reversals__isnull=True)


def expected_held(held: HeldPayment) -> int:
    """What the contract's financial account should hold."""
    contract_id = held.contract_id
    # The ledger's held balance: payments in, less releases and refunds.
    total = ledger.balance(held.ledger_account) if held.ledger_account is not None else 0
    # Less money paid but never moved into the account (move pending, failed, cancelled or not yet created; a late
    # payment never gets one).
    moved_entries = TreasuryMove.objects.filter(
        contract_id=contract_id, direction=fc.MOVE_IN, status=fc.MOVE_SUCCEEDED
    ).values_list("journal_entry_id", flat=True)
    never_moved = (
        JournalEntry.objects.filter(contract_id=contract_id, kind="payment_in", reversals__isnull=True)
        .exclude(pk__in=moved_entries)
        .values_list("pk", flat=True)
    )
    total -= _sum(Posting.objects.filter(entry_id__in=never_moved, account_id=held.ledger_account_id))
    # Plus the returned (ACH) money whose move back out has not happened yet.
    total += _sum(
        TreasuryMove.objects.filter(
            contract_id=contract_id,
            direction=fc.MOVE_OUT_REVERSAL,
            status__in=(fc.MOVE_PENDING, fc.MOVE_FAILED),
        )
    )
    # Refunds: a confirmed one lowered the ledger by `amount` but the account only by what was moved back;
    # an unconfirmed one may already have moved money back while the ledger is unchanged.
    refunds = Refund.objects.filter(contract_id=contract_id)
    done = refunds.filter(status=fc.REFUND_SUCCEEDED)
    total += _sum(done) - _sum(done, "moved_back_minor")
    total -= _sum(refunds.exclude(status=fc.REFUND_SUCCEEDED), "moved_back_minor")
    # Plus released money the ledger has let go of but the provider has not: the net before the transfer, the
    # founder fee before it moves to the platform.
    releases = _live_releases().filter(contract_id=contract_id)
    total += _sum(releases.filter(transfer_ref=""), "net_minor")
    total += _sum(releases.filter(fee_move_ref=""), "fee_minor")
    return total


def _returned_requests() -> Any:
    return PaymentEvent.objects.filter(type="payment_request.returned").values("payment_request_id")


def _processing_fees(currency: str) -> int:
    """The processor's fee on every payment received and not returned (its published price table)."""
    rows = (
        PaymentEvent.objects.filter(type="payment_request.succeeded", currency=currency, amount_minor__gt=0)
        .exclude(payment_request_id__in=_returned_requests())
        .values_list("payment_request_id", "amount_minor")
        .distinct()
    )
    adapter = provider()
    total = 0
    for _, amount in rows:
        total += adapter.estimate_processing_cost(amount_minor=int(amount or 0), currency=currency, method="ach_debit")
    return total


def expected_platform(currency: str, held_total: int) -> int:
    """What the platform balance itself should hold, given the expected total of all financial accounts."""
    clearing = ledger.account("provider_clearing", ("platform", None), currency)
    # Everything the ledger places at the provider. (`processing_costs` is an expense account: it moves no money.)
    total = -int(ledger.balance(clearing))
    # Less the fees the processor kept; the ledger books what was charged to the payer, which may differ.
    total -= _processing_fees(currency)
    # Plus money received that fits nothing and is still here (not in the ledger; a refunded one has left).
    total += _sum(
        UnmatchedPayment.objects.filter(
            currency=currency, status__in=(fc.UNMATCHED_OPEN, fc.UNMATCHED_DISMISSED)
        ).exclude(payment_event__payment_request_id__in=_returned_requests())
    )
    # Less what sits in the contracts' financial accounts.
    total -= held_total
    # Less released money in founders' connected accounts or on its way to their bank: the ledger counts it until the
    # payout is confirmed. (Distribution money left the ledger at the transfer.)
    total -= _sum(
        _live_releases().filter(currency=currency).exclude(transfer_ref="").exclude(payout__status=mc.PAYOUT_PAID),
        "net_minor",
    )
    return total


def _contract_in_progress(held: HeldPayment, cutoff: datetime) -> bool:
    contract_id = held.contract_id
    return (
        _recent(JournalEntry.objects.filter(contract_id=contract_id), cutoff, "created_at")
        or any(
            _recent(model.objects.filter(contract_id=contract_id), cutoff) for model in (TreasuryMove, Release, Refund)
        )
        # A dispute is taking a release back: the provider steps run before the ledger reversal.
        or _live_releases().filter(contract_id=contract_id, status=mc.RELEASE_REVERSED).exists()
    )


def _platform_in_progress(cutoff: datetime) -> bool:
    return (
        _recent(JournalEntry.objects.all(), cutoff, "created_at")
        or _recent(PaymentEvent.objects.all(), cutoff, "received_at")
        or any(
            _recent(model.objects.all(), cutoff)
            for model in (TreasuryMove, Release, Refund, Payout, DistributionAllocation)
        )
    )


class _Run:
    def __init__(self) -> None:
        self.mismatches: list[dict[str, Any]] = []
        self.checked = self.skipped = 0

    def compare(self, account: str, expected: int, read: Callable[[], int]) -> None:
        try:
            actual = read()
        except (ProviderError, ProviderUnavailable, DomainError) as exc:
            self.mismatches.append({"account": account, "error": str(exc)[:200] or "provider_error"})
            return
        self.checked += 1
        if actual != expected:
            self.mismatches.append({"account": account, "ledger_minor": expected, "provider_minor": actual})


def run(run_date: date | None = None, trigger: str = "command") -> ReconciliationRun:
    """One full comparison, stored as a new row. A skipped row is checked again the next day."""
    now = timezone.now()
    cutoff = now - timedelta(minutes=c.RECONCILE_GRACE_MINUTES)
    result = _Run()
    currencies: dict[str, int] = {"USD": 0}  # currency → expected total of the financial accounts
    payments = provider()
    accounts = HeldPayment.objects.exclude(Q(financial_account_id="") | Q(ledger_account__isnull=True))
    for held in accounts.select_related("ledger_account").order_by("created_at", "id").iterator(chunk_size=500):
        expected = expected_held(held)
        currencies[held.currency] = currencies.get(held.currency, 0) + expected
        if _contract_in_progress(held, cutoff):
            result.skipped += 1
            continue
        account_id = held.financial_account_id
        result.compare(account_id, expected, lambda: payments.financial_account_balance(account_id))  # noqa: B023
    for currency, held_total in currencies.items():
        if _platform_in_progress(cutoff):
            result.skipped += 1
            continue
        result.compare(
            f"platform:{currency}",
            expected_platform(currency, held_total),
            lambda: payments.platform_balance(currency),  # noqa: B023 - called at once
        )
    with transaction.atomic():
        row = ReconciliationRun.objects.create(
            run_date=run_date or now.date(),
            status=c.RUN_MISMATCHES if result.mismatches else c.RUN_OK,
            mismatches=result.mismatches,
            checked=result.checked,
            skipped=result.skipped,
            finished_at=timezone.now(),
            trigger=trigger,
        )
        if result.mismatches:
            _alert(row)
    logger.info("distributions.reconciled", extra={"run_id": str(row.pk), "status": row.status})
    return row


def _alert(row: ReconciliationRun) -> None:
    count = len(row.mismatches)
    payload = {"run_id": str(row.pk), "count": count}
    events.emit("reconciliation.mismatch", payload, dedupe_key=f"reconciliation.mismatch:{row.pk}")
    alerts.notify_admins(
        "reconciliation.mismatch",
        body=f"The daily reconciliation found {count} account(s) that do not match. Please review them.",
        payload=payload,
        area=c.MONITORING_AREA,
        path="/admin/reconciliation",
        dedupe_key=f"reconciliation.mismatch:{row.pk}",
    )
