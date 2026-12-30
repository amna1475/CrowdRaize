"""Contract statement (MILE-F08): one account of a contract's money, every number a sum over ledger postings.

Totals use effective kinds (a reversal counts under the kind it reverses, `ledger.sum_postings_grouped`), so a
reversed release lowers `released_gross_minor` instead of showing up as its own total. Nothing here is stored;
only completion freezes a copy in `StatementSnapshot` (MILE-F07).
"""

import logging
from typing import Any

from django.db import transaction
from django.db.models import OuterRef, Prefetch, QuerySet, Subquery
from django.utils import timezone

from crowdraise import ledger
from crowdraise.contracts.models import Contract
from crowdraise.funding import fees
from crowdraise.funding import held as held_mod
from crowdraise.ledger.models import JournalEntry, Posting
from crowdraise.milestones.models import Release, StatementSnapshot

logger = logging.getLogger(__name__)

HELD = "held_payments"
FOUNDER_PAYABLE = "founder_payable"
DISTRIBUTIONS = "distribution_clearing"
SHOWN = (HELD, FOUNDER_PAYABLE, DISTRIBUTIONS)
TOTAL_FIELDS = (
    "funded_minor",
    "held_balance_minor",
    "released_gross_minor",
    "fees",
    "paid_out_minor",
    "refunded_minor",
    "distributions_minor",
)
# Fixed texts per entry kind: never names, emails or bank data, and never "escrow" or "custody".
LABELS = {
    "payment_in": "Investor payment",
    "return_reversal": "Payment returned",
    "release": "Milestone release",
    "refund": "Refund",
    "payout": "Payout to founder",
    "reversal": "Reversal",
    "fee": "Platform fee",
    "distribution_in": "Distribution",
    "transfer_out": "Distribution sent to investor",
    "adjustment": "Adjustment",
}


def _by_kind(contract: Contract, account_kind: str) -> dict[str, int]:
    totals: dict[str, int] = {}
    for _cid, kind, _day, amount, _currency in ledger.sum_postings_grouped([contract.pk], account_kind=account_kind):
        totals[kind] = totals.get(kind, 0) + amount
    return totals


def _distributions(contract: Contract) -> int:
    """Money the founder paid in for this contract as distributions, less what a correction gave back (DIST-F05)."""
    sums = _by_kind(contract, DISTRIBUTIONS)
    return sums.get("distribution_in", 0) + sums.get("refund", 0)


def totals(contract: Contract) -> dict[str, Any]:
    """The statement totals in minor units of `contract.currency` (6 queries)."""
    held = _by_kind(contract, HELD)
    payable = _by_kind(contract, FOUNDER_PAYABLE)
    collected = fees.collected(contract)
    data: dict[str, Any] = {
        "funded_minor": held.get("payment_in", 0) + held.get("return_reversal", 0),
        "held_balance_minor": held_mod.balance(contract),
        "released_gross_minor": -held.get("release", 0),
        "fees": {
            "investor_minor": collected.investor_minor,
            "founder_minor": collected.founder_minor,
            "investor_refunded_minor": collected.investor_refunded_minor,
        },
        "paid_out_minor": -payable.get("payout", 0),
        "refunded_minor": -held.get("refund", 0),
        "distributions_minor": _distributions(contract),
    }
    expected = data["funded_minor"] - data["released_gross_minor"] - data["refunded_minor"]
    if expected != data["held_balance_minor"]:
        logger.error(
            "milestones.statement_mismatch",
            extra={
                "contract_id": str(contract.pk),
                "expected_held_minor": expected,
                "held_balance_minor": data["held_balance_minor"],
            },
        )
    return data


def entries(contract: Contract) -> QuerySet[JournalEntry]:
    """The contract's ledger entries, newest first, with their postings and the milestone of a release."""
    postings = Posting.objects.filter(account__kind__in=SHOWN).select_related("account")
    seq = Release.objects.filter(pk=OuterRef("ref_id")).values("milestone__seq")[:1]
    return (
        JournalEntry.objects.filter(contract_id=contract.pk)
        .annotate(milestone_seq=Subquery(seq))
        .prefetch_related(Prefetch("postings", queryset=postings, to_attr="statement_postings"))
        .order_by("-created_at", "-id")
    )


def entry_row(entry: JournalEntry) -> dict[str, Any]:
    """One statement line: the entry's signed effect on the held payment (on founder_payable for a payout, on the
    distribution's own account for a distribution)."""
    lines: list[Posting] = getattr(entry, "statement_postings", None) or list(
        entry.postings.filter(account__kind__in=SHOWN).select_related("account")
    )
    held = [p.amount_minor for p in lines if p.account.kind == HELD]
    payable = [p.amount_minor for p in lines if p.account.kind == FOUNDER_PAYABLE]
    shared = [p.amount_minor for p in lines if p.account.kind == DISTRIBUTIONS]
    amount = sum(held) if held or entry.kind != "payout" else sum(payable)
    if shared:  # a distribution never touches the held payment
        amount = sum(shared)
    label = LABELS.get(entry.kind, "Adjustment")
    seq = getattr(entry, "milestone_seq", None)
    if entry.kind == "release" and seq is not None:
        label = f"Milestone {seq} release"
    return {
        "entry_id": entry.pk,
        "kind": entry.kind,
        "created_at": entry.created_at,
        "amount_minor": int(amount),
        "ref_type": entry.ref_type,
        "ref_id": entry.ref_id,
        "label": label,
    }


def build(contract: Contract, *, include_entries: bool = False) -> dict[str, Any]:
    """The statement as JSON-ready data: totals, plus every entry (newest first) when `include_entries`."""
    data = totals(contract)
    if include_entries:
        data["entries"] = [_jsonable(entry_row(e)) for e in entries(contract)]
    return data


def _jsonable(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **row,
        "entry_id": str(row["entry_id"]),
        "created_at": row["created_at"].isoformat(),
        "ref_id": str(row["ref_id"]) if row["ref_id"] else None,
    }


def final_totals(contract: Contract) -> tuple[dict[str, Any], Any] | None:
    """The frozen totals of a completed contract and when they were taken; back-fills an empty snapshot once."""
    snapshot = StatementSnapshot.objects.filter(contract=contract).first()
    if snapshot is None:
        return None
    if not snapshot.data:
        with transaction.atomic():
            snapshot = StatementSnapshot.objects.select_for_update().get(pk=snapshot.pk)
            if not snapshot.data:
                snapshot.data = build(contract)
                snapshot.save()
    return {k: snapshot.data[k] for k in TOTAL_FIELDS if k in snapshot.data}, snapshot.generated_at or timezone.now()
