# mypy: ignore-errors
"""DIST-F02: the pure calculator and `POST /ledger/equity/{mode}` (DIST-T11 … T18)."""

from decimal import Decimal
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from hypothesis import given, settings
from hypothesis import strategies as st
from rest_framework.test import APIClient

from crowdraise.distributions import calculator as calc

from .support import API, api, make_investor

D = Decimal
weights = st.lists(st.decimals(min_value=0, max_value=1000, places=4), min_size=1, max_size=30)
amounts = st.lists(st.decimals(min_value=0, max_value=10**12, places=10), min_size=1, max_size=30)


@settings(max_examples=300, deadline=None)
@given(total=st.integers(0, 10**15), parts=weights)
def test_dist_t11_allocate_sums_exactly(total: int, parts: list[Decimal]) -> None:
    if not any(parts):
        total = 0
    shares = calc.allocate(total, parts)
    assert sum(shares) == total
    assert shares == calc.allocate(total, parts)
    whole = sum(parts, D(0))
    for share, weight in zip(shares, parts, strict=True):
        exact = D(total) * weight / whole if whole else D(0)
        assert abs(share - exact) < 1


@settings(max_examples=300, deadline=None)
@given(parts=amounts)
def test_dist_t11_split_exact_sums_exactly(parts: list[Decimal]) -> None:
    total, shares = calc.split_exact(parts)
    assert sum(shares) == total
    assert total == int(sum(parts, D(0)).quantize(D(1), rounding="ROUND_HALF_UP"))
    assert all(abs(share - part) < 1 for share, part in zip(shares, parts, strict=True))


def test_dist_t12_thirds_and_ties() -> None:
    assert calc.allocate(100, [D(1), D(1), D(1)]) == [34, 33, 33]
    assert calc.allocate(1, [D(1), D(1)]) == [1, 0]
    assert calc.allocate(0, [D(0), D(0)]) == [0, 0]
    with pytest.raises(ValueError):
        calc.allocate(1, [D(0)])


def test_dist_t13_priced_round() -> None:
    plain = calc.priced_round(800_000_000, 200_000_000)
    assert (plain.post_money_minor, plain.investor_pct) == (1_000_000_000, D("20.000000"))
    assert plain.price_per_share is None

    shares = calc.priced_round(800_000_000, 200_000_000, D("3000000"))
    assert shares.price_per_share == D("266.6666666667")
    assert shares.new_shares == D("750000")


def test_dist_t14_safe_conversion_rules() -> None:
    base = {"investment_minor": 10_000_000, "next_round_pre_money_minor": 1_000_000_000, "next_round_price": D(1000)}
    shares = D(1_000_000)

    cap = calc.safe_conversion(**base, valuation_cap_minor=500_000_000, discount_pct=D(20), pre_money_shares=shares)
    assert (cap.rule, cap.conversion_price, cap.shares) == ("cap", D("500.0000000000"), D(20_000))
    discount = calc.safe_conversion(
        **base, valuation_cap_minor=900_000_000, discount_pct=D(20), pre_money_shares=shares
    )
    assert (discount.rule, discount.conversion_price, discount.shares) == ("discount", D("800.0000000000"), D(12_500))
    neither = calc.safe_conversion(**base)
    assert (neither.rule, neither.shares) == ("round_price", D(10_000))
    odd = calc.safe_conversion(**{**base, "next_round_price": D(3000), "next_round_pre_money_minor": 3_000_000_000})
    assert odd.shares == D(3333)  # floored


def test_dist_t15_cap_table_before_and_after() -> None:
    result = calc.cap_table([("A", D(2)), ("B", D(1))], ("C", D(1)))
    assert [(h.name, h.pct) for h in result.before] == [("A", D("66.666667")), ("B", D("33.333333"))]
    assert [(h.name, h.pct) for h in result.after] == [("A", D(50)), ("B", D(25)), ("C", D(25))]
    assert calc.cap_table([("A", D(1))]).after is None


def test_dist_t16_distribution_with_more_carry_than_profit() -> None:
    result = calc.distribution(300, 500, D(50), [("a", D(10))])
    assert (result.base, result.total_minor, result.carry_forward_after_minor) == (0, 0, 200)
    assert result.holders[0].amount_minor == 0

    paid = calc.distribution(1_000_000, 400_000, D(50), [("a", D(10)), ("b", D(5))])
    assert paid.carry_forward_after_minor == 0
    assert [h.amount_minor for h in paid.holders] == [30_000, 15_000]
    loss = calc.distribution(-400, 100, D(50), [("a", D(10))])
    assert (loss.total_minor, loss.carry_forward_after_minor) == (0, 500)


SAFE = {"investment_amount": 10_000_000, "next_round_pre_money": 1_000_000_000, "next_round_price": "1000"}
BODIES: dict[str, dict[str, Any]] = {
    "priced_round": {"pre_money_valuation": 800_000_000, "investment_amount": 200_000_000},
    "safe_conversion": {**SAFE, "valuation_cap": 500_000_000, "pre_money_shares": "1000000"},
    "cap_table": {"holders": [{"name": "A", "shares": "2"}, {"name": "B", "shares": "1"}]},
    "distribution": {"net_profit": 100, "carry_forward": 0, "ratio_pct": "100", "holders": [{"id": "a", "pct": "50"}]},
}


def post(client: Any, mode: str, body: dict) -> Any:
    return client.post(f"{API}/ledger/equity/{mode}", body, format="json")


@pytest.mark.django_db
@pytest.mark.parametrize("mode", BODIES)
def test_dist_t17_every_mode_answers(mode: str) -> None:
    response = post(api(make_investor()), mode, BODIES[mode])
    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_dist_t17_values_are_strings_for_decimals_and_integers_for_money() -> None:
    data = post(api(make_investor()), "priced_round", BODIES["priced_round"]).json()
    assert (data["post_money_minor"], data["investor_pct"]) == (1_000_000_000, "20.000000")


def holders(n: int) -> list[dict]:
    return [{"name": str(i), "shares": "1"} for i in range(n)]


PAYOUT = BODIES["distribution"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("mode", "body", "field"),
    [
        ("distribution", {**PAYOUT, "ratio_pct": 50.5}, "ratio_pct"),
        ("distribution", {**PAYOUT, "net_profit": 10.5}, "net_profit"),
        ("cap_table", {"holders": holders(201)}, "holders"),
        ("cap_table", {"holders": [{"name": "A", "shares": "1"}] * 2}, "holders"),
        ("distribution", {**PAYOUT, "holders": [{"id": "a", "pct": "50"}] * 2}, "holders"),
        ("distribution", {**PAYOUT, "holders": [{"id": "a", "pct": "60"}, {"id": "b", "pct": "41"}]}, "holders"),
        ("distribution", {**PAYOUT, "ratio_pct": "101"}, "ratio_pct"),
        ("safe_conversion", {**SAFE, "valuation_cap": 500_000_000}, "pre_money_shares"),
        ("safe_conversion", {**SAFE, "pre_money_shares": "500000"}, "next_round_price"),
        ("priced_round", {"pre_money_valuation": 10**15 + 1, "investment_amount": 1}, "pre_money_valuation"),
    ],
)
def test_dist_t17_invalid_input(mode: str, body: dict, field: str) -> None:
    response = post(api(make_investor()), mode, body)
    assert response.status_code == 400, response.content
    error = response.json()["error"]
    assert error["code"] == "validation_error" and field in error["details"]["fields"], error


@pytest.mark.django_db
def test_dist_t17_unknown_mode() -> None:
    assert post(api(make_investor()), "waterfall", {}).status_code == 404


@pytest.mark.django_db
def test_dist_t18_no_writes_and_signed_out_refused() -> None:
    client = api(make_investor())
    with CaptureQueriesContext(connection) as queries:
        post(client, "cap_table", BODIES["cap_table"])
    writes = [q["sql"] for q in queries if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert writes == []
    assert post(APIClient(), "cap_table", BODIES["cap_table"]).status_code == 401
