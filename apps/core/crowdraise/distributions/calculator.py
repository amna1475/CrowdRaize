"""Exact, side-effect-free money calculator (DIST-F02, spec §8 M8.6). No Django imports.

Money is integer minor units; percentages, prices and shares are `Decimal`. Real distributions (F03, F04) and the
public calculator run this same code. Rounding happens only at the end: cents by largest remainder, so shares
always add up to the total; prices and percentages half up at output.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction
from functools import wraps
from typing import Any

PRECISION = 50
_HUNDRED = Decimal(100)
_PRICE = Decimal("1e-10")
_PCT = Decimal("1e-6")
PRICE_TOLERANCE = Decimal("0.0001")  # next round price vs pre-money ÷ shares: 0.01%


def _exact(fn: Any) -> Any:
    @wraps(fn)
    def run(*args: Any, **kwargs: Any) -> Any:
        with localcontext() as ctx:
            ctx.prec = PRECISION
            return fn(*args, **kwargs)

    return run


def _round(value: Decimal, step: Decimal) -> Decimal:
    return value.quantize(step, rounding=ROUND_HALF_UP)


def _floor(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), rounding=ROUND_FLOOR)


def _by_remainder(floors: list[int], remainders: Sequence[Any], total: int) -> list[int]:
    """Give the leftover cents to the largest remainders; ties go to the earlier index."""
    order = sorted(range(len(floors)), key=lambda i: (-remainders[i], i))
    for i in order[: total - sum(floors)]:
        floors[i] += 1
    return floors


def allocate(total_minor: int, weights: Sequence[Decimal]) -> list[int]:
    """Split `total_minor` in proportion to `weights` by largest remainder."""
    if total_minor < 0 or any(w < 0 for w in weights):
        raise ValueError("total and weights must not be negative")
    parts = [Fraction(w) for w in weights]
    whole = sum(parts, Fraction(0))
    if not whole:
        if total_minor:
            raise ValueError("a positive total needs at least one positive weight")
        return [0] * len(parts)
    exact = [total_minor * part / whole for part in parts]
    floors = [int(x // 1) for x in exact]
    return _by_remainder(floors, [x - f for x, f in zip(exact, floors, strict=True)], total_minor)


@_exact
def split_exact(amounts: Sequence[Decimal]) -> tuple[int, list[int]]:
    """Exact non-negative amounts of minor units → (their sum rounded half up, cents that add up to it)."""
    if any(a < 0 for a in amounts):
        raise ValueError("amounts must not be negative")
    total = int(_round(sum(amounts, Decimal(0)), Decimal(1)))
    floors = [int(_floor(a)) for a in amounts]
    return total, _by_remainder(floors, [a - f for a, f in zip(amounts, floors, strict=True)], total)


@dataclass(frozen=True)
class PricedRound:
    pre_money_minor: int
    investment_minor: int
    post_money_minor: int
    investor_pct: Decimal
    shares_outstanding: Decimal | None
    price_per_share: Decimal | None
    new_shares: Decimal | None


@_exact
def priced_round(pre_money_minor: int, investment_minor: int, shares_outstanding: Decimal | None = None) -> PricedRound:
    post = pre_money_minor + investment_minor
    price = new_shares = None
    if shares_outstanding is not None:
        price = _round(Decimal(pre_money_minor) / shares_outstanding, _PRICE)
        # investment ÷ price, without dividing twice (which would lose a whole share to rounding)
        new_shares = _floor(Decimal(investment_minor) * shares_outstanding / pre_money_minor)
    pct = _round(Decimal(investment_minor) * _HUNDRED / post, _PCT)
    return PricedRound(pre_money_minor, investment_minor, post, pct, shares_outstanding, price, new_shares)


@dataclass(frozen=True)
class SafeConversion:
    investment_minor: int
    next_round_pre_money_minor: int
    next_round_price: Decimal
    pre_money_shares: Decimal | None
    cap_price: Decimal | None
    discounted_price: Decimal | None
    conversion_price: Decimal
    rule: str  # cap | discount | round_price
    shares: Decimal


class PriceMismatch(ValueError):
    """`next_round_price` disagrees with `next_round_pre_money ÷ pre_money_shares`."""


@_exact
def safe_conversion(
    *,
    investment_minor: int,
    next_round_pre_money_minor: int,
    next_round_price: Decimal,
    valuation_cap_minor: int | None = None,
    discount_pct: Decimal | None = None,
    pre_money_shares: Decimal | None = None,
) -> SafeConversion:
    if pre_money_shares is not None:
        implied = Decimal(next_round_pre_money_minor) / pre_money_shares
        if abs(next_round_price - implied) > implied * PRICE_TOLERANCE:
            raise PriceMismatch
    cap_price = discounted = None
    # Candidates in preference order (a tie keeps the earlier rule); each as (rule, numerator, denominator).
    candidates: list[tuple[str, Decimal, Decimal]] = []
    if valuation_cap_minor is not None:
        if pre_money_shares is None:
            raise ValueError("a valuation cap needs pre_money_shares")
        cap_price = Decimal(valuation_cap_minor) / pre_money_shares
        candidates.append(("cap", Decimal(valuation_cap_minor), pre_money_shares))
    if discount_pct:
        discounted = next_round_price * (_HUNDRED - discount_pct) / _HUNDRED
        candidates.append(("discount", discounted, Decimal(1)))
    candidates.append(("round_price", next_round_price, Decimal(1)))
    rule, num, den = candidates[0]
    for other, n, d in candidates[1:]:
        if n * den < num * d:
            rule, num, den = other, n, d
    return SafeConversion(
        investment_minor,
        next_round_pre_money_minor,
        next_round_price,
        pre_money_shares,
        None if cap_price is None else _round(cap_price, _PRICE),
        None if discounted is None else _round(discounted, _PRICE),
        _round(num / den, _PRICE),
        rule,
        _floor(Decimal(investment_minor) * den / num),
    )


@dataclass(frozen=True)
class Holding:
    name: str
    shares: Decimal
    pct: Decimal


@dataclass(frozen=True)
class CapTable:
    total_shares_before: Decimal
    before: tuple[Holding, ...]
    total_shares_after: Decimal | None
    after: tuple[Holding, ...] | None


def _table(rows: Sequence[tuple[str, Decimal]]) -> tuple[Decimal, tuple[Holding, ...]]:
    total = sum((shares for _, shares in rows), Decimal(0))
    if not total:
        raise ValueError("a cap table needs some shares")
    return total, tuple(Holding(n, s, _round(s * _HUNDRED / total, _PCT)) for n, s in rows)


@_exact
def cap_table(holders: Sequence[tuple[str, Decimal]], new_issuance: tuple[str, Decimal] | None = None) -> CapTable:
    total, before = _table(holders)
    if new_issuance is None:
        return CapTable(total, before, None, None)
    rows = dict(holders)
    name, shares = new_issuance
    rows[name] = rows.get(name, Decimal(0)) + shares
    total_after, after = _table(list(rows.items()))
    return CapTable(total, before, total_after, after)


@dataclass(frozen=True)
class HolderAmount:
    id: str
    pct: Decimal
    exact_amount: Decimal
    amount_minor: int


@dataclass(frozen=True)
class Distribution:
    net_profit_minor: int
    carry_forward_minor: int
    ratio_pct: Decimal
    profit_after_losses_minor: int
    base: Decimal
    total_minor: int
    carry_forward_after_minor: int
    holders: tuple[HolderAmount, ...]


def carry_after(net_profit_minor: int, carry_forward_minor: int) -> int:
    """A loss adds to the carried balance; a profit reduces it, never below 0."""
    return max(0, carry_forward_minor - net_profit_minor)


@_exact
def distribution(
    net_profit_minor: int, carry_forward_minor: int, ratio_pct: Decimal, holders: Sequence[tuple[str, Decimal]]
) -> Distribution:
    after_losses = max(0, net_profit_minor - carry_forward_minor)
    base = Decimal(after_losses) * ratio_pct / _HUNDRED
    exact = [base * pct / _HUNDRED for _, pct in holders]
    total, cents = split_exact(exact)
    rows = tuple(HolderAmount(i, pct, e, c) for (i, pct), e, c in zip(holders, exact, cents, strict=True))
    return Distribution(
        net_profit_minor,
        carry_forward_minor,
        ratio_pct,
        after_losses,
        base,
        total,
        carry_after(net_profit_minor, carry_forward_minor),
        rows,
    )
