"""Daily comparison of the ledger with the payment provider's balances (DIST-F07, REL-6, A-26).

The ledger is written first and the provider is called after the commit, so on any night some steps are half done.
`expected_financial_accounts` and `expected_platform` therefore add those steps to the ledger balances; only a
difference they don't explain is a mismatch. The job never changes the ledger and never moves money.
"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet, Sum
from django.utils import timezone

from crowdraise import events, payments
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import DistributionAllocation, DistributionRefund, ReconciliationRun
from crowdraise.funding import alerts
from crowdraise.funding import constants as fc
from crowdraise.funding.models import HeldPayment, Refund, TreasuryMove, UnmatchedPayment
from crowdraise.ledger.models import JournalEntry, Posting
from crowdraise.milestones import constants as mc
from crowdraise.milestones.models import Payout, Release
from crowdraise.payments.models import PaymentEvent
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers.errors import ProviderError

logger = logging.getLogger(__name__)


@dataclass
class Snapshot:
    """What the ledger says each provider balance should be, read in one transaction."""

    accounts: list[HeldPayment]
    expected: dict[UUID, int]  # contract id -> its financial account
    unsettled: set[UUID]  # contracts whose money moved a moment ago or is in the middle of a dispute decision
    platform: dict[str, int]  # currency -> the platform balance
    platform_recent: dict[str, bool] = field(default_factory=dict)


# --- expected balances -----------------------------------------------------------------------------------------------


def _sums(rows: QuerySet[Any], amount: str = "amount_minor") -> dict[UUID, int]:
    grouped = rows.order_by().values("contract_id").annotate(total=Sum(amount))
    return {row["contract_id"]: int(row["total"] or 0) for row in grouped if row["contract_id"] is not None}


def _posted_releases() -> QuerySet[Release]:
    """Releases whose ledger entry stands (not reversed by a dispute decision)."""
    undone = JournalEntry.objects.filter(reverses=OuterRef("journal_entry"))
    return Release.objects.filter(journal_entry__isnull=False).filter(~Exists(undone))


def expected_financial_accounts() -> dict[UUID, int]:
    """Per contract, what its financial account should hold:

      ledger `held_payments`                         every paid, unreleased, unrefunded dollar
    − paid but not moved in yet                      still on the platform balance
    + an ACH return's money not moved out yet        the ledger already gave it back
    + net of releases not transferred yet            the ledger already released it
    + fee of releases not moved to the platform yet  the same, for CrowdRaise's fee
    − taken out by refunds that are not booked yet   the ledger follows when the bank confirms
    """
    total: dict[UUID, int] = defaultdict(int)

    def add(values: dict[UUID, int], sign: int) -> None:
        for contract_id, amount in values.items():
            total[contract_id] += sign * amount

    held = Posting.objects.filter(account__kind="held_payments", account__owner_type="contract").order_by()
    for row in held.values("account__owner_id").annotate(total=Sum("amount_minor")):
        total[row["account__owner_id"]] += int(row["total"] or 0)
    moves = TreasuryMove.objects.filter(status__in=(fc.MOVE_PENDING, fc.MOVE_FAILED))
    add(_sums(moves.filter(direction=fc.MOVE_IN)), -1)
    add(_sums(moves.filter(direction=fc.MOVE_OUT_REVERSAL)), +1)
    releases = _posted_releases()
    add(_sums(releases.filter(transfer_ref=""), "net_minor"), +1)
    add(_sums(releases.filter(fee_move_ref=""), "fee_minor"), +1)
    add(_sums(Refund.objects.filter(status__in=fc.REFUND_OPEN), "moved_back_minor"), -1)
    return total


def expected_platform(currency: str, financial_accounts: int) -> int:
    """What the platform's own balance should be:

        −`provider_clearing`                everything the ledger places at the provider (credits are money there)
      − `processing_costs`                  kept by the provider, it never reached a balance
      − all financial accounts              counted on their own
      − released, not paid out yet          sits in the founders' connected accounts
      + parked payments not decided yet     real money that is not in the ledger (net of the provider's cost)
      − cost of parked payments sent back   the payer got everything, the provider kept its cost

    Distributions need no term: their ledger entry follows the transfer, and the investor's connected account belongs
    to the investor's side of the ledger from then on.
    """

    def ledger_total(kind: str) -> int:
        rows = Posting.objects.filter(account__kind=kind, account__currency=currency)
        return int(rows.aggregate(total=Sum("amount_minor"))["total"] or 0)

    paid = Payout.objects.filter(release=OuterRef("pk"), status=mc.PAYOUT_PAID)
    connected = (
        _posted_releases()
        .filter(currency=currency)
        .exclude(transfer_ref="")
        .filter(~Exists(paid))
        .aggregate(total=Sum("net_minor"))["total"]
    )
    parked = UnmatchedPayment.objects.filter(currency=currency, payment_event__type="payment_request.succeeded")
    open_net = parked.filter(status=fc.UNMATCHED_OPEN).aggregate(
        amount=Sum("amount_minor"), fee=Sum("payment_event__fee_minor")
    )
    refunded_fee = parked.filter(status=fc.UNMATCHED_REFUNDED).aggregate(fee=Sum("payment_event__fee_minor"))["fee"]
    return (
        -ledger_total("provider_clearing")
        - ledger_total("processing_costs")
        - financial_accounts
        - int(connected or 0)
        + int(open_net["amount"] or 0)
        - int(open_net["fee"] or 0)
        - int(refunded_fee or 0)
    )


def _unsettled(cutoff: datetime) -> set[UUID]:
    """Contracts to look at tomorrow: something moved after `cutoff`, or a dispute decision is taking a release back
    (its provider steps are done one by one before the ledger entry is reversed)."""
    found: set[UUID] = set()
    recent = Q(updated_at__gte=cutoff)
    for rows in (
        TreasuryMove.objects.filter(recent),
        Release.objects.filter(recent),
        Refund.objects.filter(recent, contract__isnull=False),
        _posted_releases().filter(status=mc.RELEASE_REVERSED),
    ):
        found.update(rows.order_by().values_list("contract_id", flat=True).distinct())
    found.discard(None)  # type: ignore[arg-type]
    return found


def _platform_recent(currency: str, cutoff: datetime) -> bool:
    """Did anything that changes the platform balance happen after `cutoff`?"""
    recent = Q(updated_at__gte=cutoff)
    return (
        PaymentEvent.objects.filter(currency=currency, received_at__gte=cutoff).exists()
        or Posting.objects.filter(currency=currency, created_at__gte=cutoff).exists()
        or TreasuryMove.objects.filter(recent, currency=currency).exists()
        or Refund.objects.filter(recent, currency=currency).exists()
        or DistributionRefund.objects.filter(recent, currency=currency).exists()
        or DistributionAllocation.objects.filter(
            recent, distribution__currency=currency, transfer_started_at__isnull=False
        ).exists()
        or _posted_releases().filter(currency=currency, status=mc.RELEASE_REVERSED).exists()
    )


def snapshot(now: datetime | None = None) -> Snapshot:
    cutoff = (now or timezone.now()) - c.RECENT
    with transaction.atomic():
        accounts = list(HeldPayment.objects.exclude(financial_account_id="").order_by("created_at", "id"))
        expected = expected_financial_accounts()
        by_currency: dict[str, int] = defaultdict(int)
        for held in accounts:
            by_currency[held.currency] += expected.get(held.contract_id, 0)
        currencies = set(
            Posting.objects.filter(account__kind="provider_clearing")
            .order_by()
            .values_list("currency", flat=True)
            .distinct()
        ) | set(by_currency)
        return Snapshot(
            accounts=accounts,
            expected=expected,
            unsettled=_unsettled(cutoff),
            platform={code: expected_platform(code, by_currency[code]) for code in sorted(currencies)},
            platform_recent={code: _platform_recent(code, cutoff) for code in currencies},
        )


# --- the run ---------------------------------------------------------------------------------------------------------


def _read(call: Any) -> tuple[int, str]:
    """`(balance, "")`, or `(0, error code)` when the provider could not answer."""
    try:
        return int(call()), ""
    except ProviderError as exc:
        return 0, (str(exc) or "provider_error")[:50]
    except DomainError as exc:  # includes an open circuit breaker
        return 0, exc.code[:50]


def run(run_date: date | None = None, trigger: str = "beat") -> ReconciliationRun:
    """Compare every balance now and store a new row for `run_date` (today by default)."""
    if trigger not in c.TRIGGERS:
        raise ValueError(f"unknown trigger {trigger!r}")
    ledger = snapshot()
    provider = payments.provider()
    mismatches: list[dict[str, Any]] = []
    checked = skipped = 0
    for held in ledger.accounts:
        if held.contract_id in ledger.unsettled:
            skipped += 1
            continue
        account_id = held.financial_account_id
        actual, error = _read(lambda ref=account_id: provider.financial_account_balance(ref))
        checked += 1
        _compare(mismatches, account_id, ledger.expected.get(held.contract_id, 0), actual, error)
    for currency, expected in ledger.platform.items():
        actual, error = _read(lambda code=currency: provider.platform_balance(code))
        if not error and actual != expected and ledger.platform_recent[currency]:
            skipped += 1  # money is moving right now; tomorrow's run looks again
            continue
        checked += 1
        _compare(mismatches, f"platform:{currency}", expected, actual, error)
    return _store(run_date or timezone.now().date(), trigger, mismatches, checked, skipped)


def _compare(found: list[dict[str, Any]], account: str, expected: int, actual: int, error: str) -> None:
    if error:
        found.append({"account": account, "error": error})
    elif actual != expected:
        found.append({"account": account, "ledger_minor": expected, "provider_minor": actual})


def _store(
    run_date: date, trigger: str, mismatches: list[dict[str, Any]], checked: int, skipped: int
) -> ReconciliationRun:
    with transaction.atomic():
        row = ReconciliationRun.objects.create(
            run_date=run_date,
            trigger=trigger,
            status=c.RUN_MISMATCHES if mismatches else c.RUN_OK,
            mismatches=mismatches,
            checked=checked,
            skipped=skipped,
            finished_at=timezone.now(),
        )
        if mismatches:
            _alert(row, len(mismatches))
    log = logger.error if mismatches else logger.info
    log(
        "distributions.reconciled",
        extra={"run_id": str(row.pk), "checked": checked, "skipped": skipped, "mismatches": len(mismatches)},
    )
    return row


def _alert(row: ReconciliationRun, count: int) -> None:
    """Counts only: the figures are on the admin page."""
    payload = {"run_id": str(row.pk), "count": count}
    events.emit("reconciliation.mismatch", payload, dedupe_key=f"reconciliation.mismatch:{row.pk}")
    alerts.notify_admins(
        "reconciliation.mismatch",
        body=f"{count} balance(s) at the payment provider differ from the ledger. Please check them.",
        payload=payload,
        area=c.RECONCILE_AREA,
        path="/admin/reconciliation",
        dedupe_key=f"reconciliation.mismatch:{row.pk}",
    )
