"""The double-entry ledger (FUND-F01). Every balance is derived from postings; nothing is stored or cached.

Sign convention (FUND-A7): `amount_minor` positive = debit, negative = credit; the postings of one entry sum to 0.
Callers pass an idempotency key derived from the cause (`payment_in:{provider_event_id}`, `refund:{refund_id}`).
"""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from django.db import IntegrityError, connection, models, transaction
from django.db.models import QuerySet, Sum

from crowdraise.audit import services as audit
from crowdraise.ledger import constants as c
from crowdraise.ledger.exceptions import LedgerCurrencyMismatch, LedgerIdempotencyConflict, LedgerImbalance
from crowdraise.ledger.models import JournalEntry, LedgerAccount, Posting
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)
Owner = tuple[str, UUID | None] | models.Model
Line = tuple[LedgerAccount, int]


PostingSum = tuple[UUID, str, date | None, int, str]


@dataclass(frozen=True)
class StatementLine:
    entry_id: UUID
    kind: str
    ref_type: str
    ref_id: UUID | None
    amount_minor: int
    balance_after_minor: int
    created_at: datetime


def _owner(owner: Owner) -> tuple[str, UUID | None]:
    if isinstance(owner, models.Model):
        owner_type = c.OWNER_TYPE_BY_MODEL.get(owner._meta.label_lower)
        if owner_type is None:
            raise ValueError(f"no ledger owner type for {owner._meta.label}")
        return owner_type, owner.pk
    owner_type, owner_id = owner
    if owner_type not in c.OWNER_TYPES:
        raise ValueError(f"unknown ledger owner type {owner_type!r}")
    if (owner_type == "platform") != (owner_id is None):
        raise ValueError("only platform accounts have no owner id")
    return owner_type, owner_id


def account(kind: str, owner: Owner, currency: str = "USD") -> LedgerAccount:
    """The account for (kind, owner, currency), created on first use; safe under concurrent callers."""
    if kind not in c.ACCOUNT_KINDS:
        raise ValueError(f"unknown ledger account kind {kind!r}")
    owner_type, owner_id = _owner(owner)
    code = money.validate_currency(currency)
    lookup = {"kind": kind, "owner_type": owner_type, "owner_id": owner_id, "currency": code}
    found = LedgerAccount.objects.filter(**lookup).first()
    if found is not None:
        return found
    try:
        with transaction.atomic():
            return LedgerAccount.objects.create(**lookup)
    except IntegrityError:
        return LedgerAccount.objects.get(**lookup)


def _validate(lines: Sequence[Line]) -> str:
    if len(lines) < 2:
        raise ValueError("a ledger entry needs at least two lines")
    for acct, amount in lines:
        if isinstance(amount, bool) or not isinstance(amount, int):
            raise TypeError("ledger amounts must be int minor units")
        if amount == 0:
            raise ValueError("ledger lines must not be zero")
        if not isinstance(acct, LedgerAccount):
            raise TypeError("ledger lines take LedgerAccount objects")
    currencies = {acct.currency for acct, _ in lines}
    if len(currencies) != 1:
        raise LedgerCurrencyMismatch({"currencies": sorted(currencies)})
    total = sum(amount for _, amount in lines)
    if total != 0:
        raise LedgerImbalance({"sum_minor": total})
    return currencies.pop()


def _line_set(lines: Iterable[tuple[Any, int]]) -> set[tuple[UUID, int]]:
    return {(acct if isinstance(acct, UUID) else acct.pk, amount) for acct, amount in lines}


def _existing(idempotency_key: str, lines: Sequence[Line]) -> JournalEntry | None:
    entry = JournalEntry.objects.filter(idempotency_key=idempotency_key).first()
    if entry is None:
        return None
    stored = set(entry.postings.values_list("account_id", "amount_minor"))
    if stored != _line_set(lines):
        raise LedgerIdempotencyConflict(idempotency_key)
    return entry


def _audit_actor(created_by: UUID | None) -> Any:
    if created_by is None:
        return None
    from crowdraise.accounts.models import User

    return User.objects.filter(pk=created_by).first()


def post(
    kind: str,
    ref: tuple[str, UUID | None],
    lines: Sequence[Line],
    idempotency_key: str,
    *,
    contract_id: UUID | None = None,
    memo: str = "",
    created_by: UUID | None = None,
    reverses: JournalEntry | None = None,
) -> JournalEntry:
    """Write one balanced entry, or return the stored one for a repeated key with the same lines."""
    currency = _validate(lines)
    if not idempotency_key or len(idempotency_key) > 200:
        raise ValueError("idempotency_key must be 1 to 200 characters")
    if len(memo) > c.MEMO_MAX:
        raise ValueError(f"memo is longer than {c.MEMO_MAX} characters")
    ref_type, ref_id = ref
    existing = _existing(idempotency_key, lines)
    if existing is not None:
        return existing
    try:
        with transaction.atomic():
            entry = JournalEntry.objects.create(
                kind=kind,
                ref_type=ref_type,
                ref_id=ref_id,
                currency=currency,
                idempotency_key=idempotency_key,
                contract_id=contract_id,
                created_by=created_by,
                memo=memo,
                reverses=reverses,
            )
            Posting.objects.bulk_create(
                [Posting(entry=entry, account=acct, amount_minor=amount, currency=currency) for acct, amount in lines]
            )
            audit.record(
                actor=_audit_actor(created_by),
                action="ledger.posted",
                target_type="journal_entry",
                target_id=entry.pk,
                data={
                    "kind": kind,
                    "ref_type": ref_type,
                    "ref_id": str(ref_id) if ref_id else None,
                    "currency": currency,
                    "total_debit_minor": sum(amount for _, amount in lines if amount > 0),
                    "lines": [{"account_id": str(acct.pk), "amount_minor": amount} for acct, amount in lines],
                },
            )
    except IntegrityError:
        existing = _existing(idempotency_key, lines)
        if existing is None:
            raise
        return existing
    logger.info(
        "ledger.posted",
        extra={"entry_id": str(entry.pk), "kind": kind, "currency": currency, "lines": len(lines)},
    )
    return entry


def balance(acct: LedgerAccount) -> int:
    return int(Posting.objects.filter(account=acct).aggregate(total=Sum("amount_minor"))["total"] or 0)


def balances(accounts: Iterable[LedgerAccount]) -> dict[UUID, int]:
    ids = [a.pk for a in accounts]
    out: dict[UUID, int] = dict.fromkeys(ids, 0)
    rows = Posting.objects.filter(account_id__in=ids).values("account_id").annotate(total=Sum("amount_minor"))
    for row in rows:
        out[row["account_id"]] = int(row["total"])
    return out


def reverse(entry: JournalEntry, *, idempotency_key: str, reason: str, created_by: UUID | None = None) -> JournalEntry:
    """Post the negated lines of `entry` (kind `reversal`). An entry can be reversed once."""
    other = JournalEntry.objects.filter(reverses=entry).exclude(idempotency_key=idempotency_key).first()
    if other is not None:
        raise DomainError(
            "already_reversed", "This ledger entry was already reversed.", 409, {"reversal_id": str(other.pk)}
        )
    lines = [(p.account, -p.amount_minor) for p in entry.postings.select_related("account")]
    return post(
        "reversal",
        (entry.ref_type, entry.ref_id),
        lines,
        idempotency_key,
        contract_id=entry.contract_id,
        memo=reason[: c.MEMO_MAX],
        created_by=created_by,
        reverses=entry,
    )


def entries_for(ref_type: str, ref_id: UUID) -> QuerySet[JournalEntry]:
    return (
        JournalEntry.objects.filter(ref_type=ref_type, ref_id=ref_id)
        .prefetch_related("postings")
        .order_by("created_at", "id")
    )


def entries_for_keys(idempotency_keys: Sequence[str]) -> list[JournalEntry]:
    return list(JournalEntry.objects.filter(idempotency_key__in=list(idempotency_keys)).order_by("created_at", "id"))


def entries_for_contract(contract_id: UUID) -> QuerySet[JournalEntry]:
    return (
        JournalEntry.objects.filter(contract_id=contract_id).prefetch_related("postings").order_by("created_at", "id")
    )


def sum_postings(acct: LedgerAccount, *, contract_id: UUID | None = None, kinds: Sequence[str] | None = None) -> int:
    qs = Posting.objects.filter(account=acct)
    if contract_id is not None:
        qs = qs.filter(entry__contract_id=contract_id)
    if kinds is not None:
        qs = qs.filter(entry__kind__in=list(kinds))
    return int(qs.aggregate(total=Sum("amount_minor"))["total"] or 0)


_STATEMENT_SQL = """
WITH lines AS (
    SELECT e.id AS entry_id, e.kind, e.ref_type, e.ref_id, p.amount_minor, p.created_at,
           SUM(p.amount_minor) OVER (ORDER BY p.created_at, p.id ROWS UNBOUNDED PRECEDING) AS balance_after
    FROM ledger_posting p JOIN ledger_journalentry e ON e.id = p.entry_id
    WHERE p.account_id = %s
)
SELECT entry_id, kind, ref_type, ref_id, amount_minor, balance_after, created_at FROM lines
WHERE (%s::timestamptz IS NULL OR created_at >= %s::timestamptz)
  AND (%s::timestamptz IS NULL OR created_at < %s::timestamptz)
ORDER BY created_at, entry_id
"""


def statement_lines(
    acct: LedgerAccount, *, since: datetime | None = None, until: datetime | None = None
) -> list[StatementLine]:
    """Every posting on `acct` with the running balance after it (window function; nothing stored)."""
    with connection.cursor() as cursor:
        cursor.execute(_STATEMENT_SQL, [acct.pk, since, since, until, until])
        rows = cursor.fetchall()
    return [StatementLine(r[0], r[1], r[2], r[3], int(r[4]), int(r[5]), r[6]) for r in rows]


_GROUPED_SQL = """
SELECT e.contract_id, COALESCE(orig.kind, e.kind) AS effective_kind,
       CASE WHEN %s THEN (e.created_at AT TIME ZONE 'UTC')::date END AS day,
       SUM(p.amount_minor), p.currency
FROM ledger_posting p
JOIN ledger_ledgeraccount a ON a.id = p.account_id
JOIN ledger_journalentry e ON e.id = p.entry_id
LEFT JOIN ledger_journalentry orig ON orig.id = e.reverses_id
WHERE a.kind = %s AND e.contract_id = ANY(%s::uuid[])
  AND (%s::timestamptz IS NULL OR e.created_at >= %s::timestamptz)
GROUP BY 1, 2, 3, 5
ORDER BY 1, 3 NULLS FIRST, 2, 5
"""


def sum_postings_grouped(
    contract_ids: Sequence[UUID], *, account_kind: str, by_day: bool = False, since: datetime | None = None
) -> list[PostingSum]:
    """Σ postings on accounts of `account_kind` per (contract, effective kind[, UTC day], currency), one query.

    Effective kind: a reversal counts under the kind of the entry it reverses (DASH-F01).
    """
    if not contract_ids:
        return []
    with connection.cursor() as cursor:
        cursor.execute(_GROUPED_SQL, [by_day, account_kind, [str(i) for i in contract_ids], since, since])
        return [(r[0], r[1], r[2], int(r[3]), r[4]) for r in cursor.fetchall()]
