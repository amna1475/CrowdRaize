"""Exact equity and distribution arithmetic (DIST-F02, spec §8 M8.6). Pure: no Django, no I/O, no floats.

Real distributions (F03, F04) and the public calculator use these same functions, so they cannot drift apart. Money is
an integer in minor units; percentages are `Decimal` points (12.5 means 12.5 %). Everything is computed with 50 digits
and rounded only at the end: cents by largest remainder, so the parts always add up to the total.
"""

import functools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, Context, Decimal, localcontext

PRECISION = 50
HUNDRED = Decimal(100)
MAX_HOLDERS = 200
PRICE_TOLERANCE = Decimal("0.0001")  # 0.01 %


class CalculatorError(ValueError):
    """An input that makes no sense. `field` names it for the API."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


def _exact[**P, T](fn: Callable[P, T]) -> Callable[P, T]:
    @functools.wraps(fn)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        with localcontext(Context(prec=PRECISION, rounding=ROUND_HALF_EVEN)):
            return fn(*args, **kwargs)

    return run


# --- splitting cents -------------------------------------------------------------------------------------------------


def _largest_remainder(total_minor: int, exact: Sequence[Decimal]) -> list[int]:
    """Round `exact` (which sums to about `total_minor`) to whole cents that sum to exactly `total_minor`."""
    floors = [int(x.to_integral_value(rounding=ROUND_FLOOR)) for x in exact]
    missing = total_minor - sum(floors)
    by_remainder = sorted(range(len(exact)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in by_remainder[:missing]:
        floors[i] += 1
    return floors


@_exact
def allocate(total_minor: int, weights: Sequence[Decimal]) -> list[int]:
    """Share `total_minor` in proportion to `weights` by largest remainder; ties go to the earlier index."""
    if total_minor < 0 or any(w < 0 for w in weights):
        raise ValueError("total and weights must not be negative")
    weight_sum = sum((Decimal(w) for w in weights), Decimal(0))
    if weight_sum == 0:
        if total_minor:
            raise ValueError("cannot share a positive total over zero weights")
        return [0] * len(weights)
    return _largest_remainder(total_minor, [Decimal(total_minor) * Decimal(w) / weight_sum for w in weights])


@_exact
def split_exact(amounts: Sequence[Decimal]) -> tuple[int, list[int]]:
    """Turn exact entitlements into cents: total = their sum rounded half up, then largest remainder."""
    if any(a < 0 for a in amounts):
        raise ValueError("amounts must not be negative")
    total = int(sum(amounts, Decimal(0)).to_integral_value(rounding=ROUND_HALF_UP))
    return total, _largest_remainder(total, amounts)


# --- one investor's entitlement (used by F03) ------------------------------------------------------------------------


@_exact
def equity_base(net_profit_minor: int, carry_forward_minor: int) -> int:
    """Profit left after earlier losses; never negative."""
    return max(0, net_profit_minor - carry_forward_minor)


@_exact
def carry_after(net_profit_minor: int, carry_forward_minor: int) -> int:
    """A loss adds to the carried losses, a profit uses them up; never below 0."""
    return max(0, carry_forward_minor - net_profit_minor)


@_exact
def equity_share(base_minor: int, ratio_pct: Decimal, equity_pct: Decimal) -> Decimal:
    return Decimal(base_minor) * ratio_pct / HUNDRED * equity_pct / HUNDRED


@_exact
def revenue_share(revenue_minor: int, share_pct: Decimal) -> Decimal:
    return Decimal(revenue_minor) * share_pct / HUNDRED


# --- calculator modes ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PricedRound:
    pre_money_minor: int
    investment_minor: int
    post_money_minor: int
    investor_pct: Decimal
    existing_pct: Decimal
    shares_outstanding: Decimal | None
    price_per_share_minor: Decimal | None
    new_shares: int | None
    shares_after: Decimal | None


@_exact
def priced_round(pre_money_minor: int, investment_minor: int, shares_outstanding: Decimal | None = None) -> PricedRound:
    post = pre_money_minor + investment_minor
    investor = Decimal(investment_minor) / post * HUNDRED
    price: Decimal | None = None
    new_shares: int | None = None
    if shares_outstanding is not None:
        price = Decimal(pre_money_minor) / shares_outstanding
        # Multiply first: dividing by an already rounded price could lose a whole share.
        exact_shares = Decimal(investment_minor) * shares_outstanding / pre_money_minor
        new_shares = int(exact_shares.to_integral_value(rounding=ROUND_FLOOR))
    return PricedRound(
        pre_money_minor=pre_money_minor,
        investment_minor=investment_minor,
        post_money_minor=post,
        investor_pct=investor,
        existing_pct=HUNDRED - investor,
        shares_outstanding=shares_outstanding,
        price_per_share_minor=price,
        new_shares=new_shares,
        shares_after=shares_outstanding + new_shares
        if shares_outstanding is not None and new_shares is not None
        else None,
    )


@dataclass(frozen=True)
class SafeConversion:
    investment_minor: int
    valuation_cap_minor: int | None
    discount_pct: Decimal | None
    next_round_pre_money_minor: int
    next_round_price_minor: Decimal
    pre_money_shares: Decimal | None
    cap_price_minor: Decimal | None
    discounted_price_minor: Decimal | None
    conversion_price_minor: Decimal
    rule: str  # "cap" | "discount" | "round_price"
    shares: int
    value_at_round_price_minor: Decimal
    ownership_pct: Decimal | None  # of the shares before the round plus the converted ones


@_exact
def safe_conversion(
    investment_minor: int,
    next_round_pre_money_minor: int,
    next_round_price_minor: Decimal,
    *,
    valuation_cap_minor: int | None = None,
    discount_pct: Decimal | None = None,
    pre_money_shares: Decimal | None = None,
) -> SafeConversion:
    """The investor converts at the lowest price that applies. A cap needs `pre_money_shares` (DIST-A7)."""
    if valuation_cap_minor is not None and pre_money_shares is None:
        raise CalculatorError("pre_money_shares", "Needed to work out the price at the valuation cap.")
    if discount_pct is not None and discount_pct >= HUNDRED:
        raise CalculatorError("discount_pct", "Must be below 100.")
    if pre_money_shares is not None:
        implied = Decimal(next_round_pre_money_minor) / pre_money_shares
        if abs(next_round_price_minor - implied) > implied * PRICE_TOLERANCE:
            raise CalculatorError("next_round_price", "Must equal the pre-money valuation divided by the shares.")
    cap_price = (
        Decimal(valuation_cap_minor) / pre_money_shares
        if valuation_cap_minor is not None and pre_money_shares is not None
        else None
    )
    discounted = next_round_price_minor * (HUNDRED - discount_pct) / HUNDRED if discount_pct is not None else None
    rule, price = "round_price", next_round_price_minor
    if discounted is not None and discounted < price:
        rule, price = "discount", discounted
    if cap_price is not None and cap_price < price:
        rule, price = "cap", cap_price
    shares = int((Decimal(investment_minor) / price).to_integral_value(rounding=ROUND_FLOOR))
    if rule == "cap" and pre_money_shares is not None and valuation_cap_minor is not None:
        exact_shares = Decimal(investment_minor) * pre_money_shares / valuation_cap_minor
        shares = int(exact_shares.to_integral_value(rounding=ROUND_FLOOR))
    return SafeConversion(
        investment_minor=investment_minor,
        valuation_cap_minor=valuation_cap_minor,
        discount_pct=discount_pct,
        next_round_pre_money_minor=next_round_pre_money_minor,
        next_round_price_minor=next_round_price_minor,
        pre_money_shares=pre_money_shares,
        cap_price_minor=cap_price,
        discounted_price_minor=discounted,
        conversion_price_minor=price,
        rule=rule,
        shares=shares,
        value_at_round_price_minor=shares * next_round_price_minor,
        ownership_pct=Decimal(shares) / (pre_money_shares + shares) * HUNDRED if pre_money_shares is not None else None,
    )


@dataclass(frozen=True)
class CapTableRow:
    name: str
    shares_before: Decimal
    pct_before: Decimal
    shares_after: Decimal
    pct_after: Decimal


@dataclass(frozen=True)
class CapTable:
    total_before: Decimal
    total_after: Decimal
    rows: list[CapTableRow]


def _check_holders(names: Sequence[str]) -> None:
    if not 1 <= len(names) <= MAX_HOLDERS:
        raise CalculatorError("holders", f"Give 1 to {MAX_HOLDERS} holders.")
    if len(set(names)) != len(names):
        raise CalculatorError("holders", "Each holder may appear only once.")


@_exact
def cap_table(holders: Sequence[tuple[str, Decimal]], new_issuance: tuple[str, Decimal] | None = None) -> CapTable:
    """Ownership before and after an optional new issue of shares. A new holder shows 0 before."""
    names = [name for name, _ in holders]
    _check_holders(names)
    before = sum((shares for _, shares in holders), Decimal(0))
    if before <= 0:
        raise CalculatorError("holders", "The holders must own at least one share together.")
    issued = dict(holders)
    order = list(names)
    if new_issuance is not None:
        name, shares = new_issuance
        if name not in issued:
            order.append(name)
        issued[name] = issued.get(name, Decimal(0)) + shares
    after = sum(issued.values(), Decimal(0))
    owned = dict(holders)
    rows = [
        CapTableRow(
            name=name,
            shares_before=owned.get(name, Decimal(0)),
            pct_before=owned.get(name, Decimal(0)) / before * HUNDRED,
            shares_after=issued[name],
            pct_after=issued[name] / after * HUNDRED,
        )
        for name in order
    ]
    return CapTable(total_before=before, total_after=after, rows=rows)


@dataclass(frozen=True)
class DistributionRow:
    id: str
    pct: Decimal
    exact_amount: Decimal
    amount_minor: int


@dataclass(frozen=True)
class DistributionResult:
    net_profit_minor: int
    carry_forward_minor: int
    profit_after_losses_minor: int
    ratio_pct: Decimal
    distributable_exact: Decimal
    total_minor: int
    carry_forward_after_minor: int
    rows: list[DistributionRow]


@_exact
def distribution(
    net_profit_minor: int, carry_forward_minor: int, ratio_pct: Decimal, holders: Sequence[tuple[str, Decimal]]
) -> DistributionResult:
    """Equity distribution: (profit − carried losses) × ratio, then each holder's percentage of it."""
    _check_holders([holder_id for holder_id, _ in holders])
    if sum((pct for _, pct in holders), Decimal(0)) > HUNDRED:
        raise CalculatorError("holders", "The percentages add up to more than 100.")
    base = equity_base(net_profit_minor, carry_forward_minor)
    exact = [equity_share(base, ratio_pct, pct) for _, pct in holders]
    total, cents = split_exact(exact)
    return DistributionResult(
        net_profit_minor=net_profit_minor,
        carry_forward_minor=carry_forward_minor,
        profit_after_losses_minor=base,
        ratio_pct=ratio_pct,
        distributable_exact=Decimal(base) * ratio_pct / HUNDRED,
        total_minor=total,
        carry_forward_after_minor=carry_after(net_profit_minor, carry_forward_minor),
        rows=[
            DistributionRow(id=holder_id, pct=pct, exact_amount=x, amount_minor=amount)
            for (holder_id, pct), x, amount in zip(holders, exact, cents, strict=True)
        ],
    )
