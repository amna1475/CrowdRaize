"""Ledger (FUND-F01): `from crowdraise import ledger; ledger.post(...)`. Import-safe before apps are ready.

ledger.account(kind, owner, currency="USD") -> LedgerAccount
ledger.post(kind, ref, lines, idempotency_key, *, contract_id=None, memo="", created_by=None, reverses=None)
ledger.balance(account) / ledger.balances(accounts) / ledger.reverse(entry, *, idempotency_key, reason)
ledger.entries_for(ref_type, ref_id) / entries_for_contract(contract_id) / sum_postings(...) / statement_lines(...)
ledger.sum_postings_grouped(contract_ids, *, account_kind, by_day=False, since=None)  (DASH-F01)
"""

from typing import Any

__all__ = [
    "LedgerCurrencyMismatch",
    "LedgerIdempotencyConflict",
    "LedgerImbalance",
    "account",
    "balance",
    "balances",
    "entries_for",
    "entries_for_contract",
    "entries_for_keys",
    "post",
    "reverse",
    "statement_lines",
    "sum_postings",
    "sum_postings_grouped",
]

_SERVICES = {
    "account",
    "balance",
    "balances",
    "entries_for",
    "entries_for_contract",
    "entries_for_keys",
    "post",
    "reverse",
    "statement_lines",
    "sum_postings",
    "sum_postings_grouped",
}
_EXCEPTIONS = {"LedgerCurrencyMismatch", "LedgerIdempotencyConflict", "LedgerImbalance"}


def __getattr__(name: str) -> Any:
    if name in _SERVICES:
        from crowdraise.ledger import services

        return getattr(services, name)
    if name in _EXCEPTIONS:
        from crowdraise.ledger import exceptions

        return getattr(exceptions, name)
    raise AttributeError(name)
