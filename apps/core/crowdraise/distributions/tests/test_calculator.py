# mypy: ignore-errors
"""DIST-T11 … DIST-T18: the equity and distribution calculator (F02)."""

import time
from decimal import Decimal as D

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from hypothesis import given, settings
from hypothesis import strategies as st

from crowdraise.audit.models import AuditLog
from crowdraise.contracts.tests.helpers import client_for
from crowdraise.distributions import calculator
from crowdraise.distributions.tests.support import API, code, fields, make_investor

weights = st.lists(st.decimals(0, 10**9, places=6, allow_nan=False), min_size=1, max_size=40)


@settings(max_examples=150, deadline=None)
@given(total=st.integers(0, 10**15), parts=weights)
def test_dist_t11_allocate_is_exact(total, parts):
    if sum(parts) == 0:
        if total:
            with pytest.raises(ValueError, match="zero weights"):
                calculator.allocate(total, parts)
        else:
            assert calculator.allocate(0, parts) == [0] * len(parts)
        return
    out = calculator.allocate(total, parts)
    assert sum(out) == total and out == calculator.allocate(total, parts)
    whole = sum(parts)
    assert all(abs(D(x) - D(total) * w / whole) < D("1.0001") for x, w in zip(out, parts, strict=True))


@settings(max_examples=150, deadline=None)
@given(amounts=st.lists(st.decimals(0, 10**12, places=8, allow_nan=False), min_size=0, max_size=40))
def test_dist_t11_split_exact_is_exact(amounts):
    total, cents = calculator.split_exact(amounts)
    assert sum(cents) == total and (total, cents) == calculator.split_exact(amounts)
    assert abs(D(total) - sum(amounts, D(0))) <= D("0.5")
    assert all(abs(D(x) - a) <= 1 for x, a in zip(cents, amounts, strict=True))


def test_dist_t12_ties_go_to_the_first():
    assert calculator.allocate(100, [D(1)] * 3) == [34, 33, 33]
    assert calculator.allocate(101, [D(1)] * 3) == [34, 34, 33]
    assert calculator.split_exact([D("0.5"), D("0.5")]) == (1, [1, 0])


def test_dist_t13_priced_round():
    plain = calculator.priced_round(400_000_000, 100_000_000)
    assert (plain.post_money_minor, plain.investor_pct, plain.price_per_share_minor) == (500_000_000, D(20), None)
    with_shares = calculator.priced_round(400_000_000, 100_000_000, D(3_000_000))
    assert with_shares.price_per_share_minor.quantize(D("0.0001")) == D("133.3333")
    assert with_shares.new_shares == 750_000 and with_shares.shares_after == 3_750_000


def test_dist_t14_safe_rules():
    base = {"investment_minor": 10_000_000, "next_round_pre_money_minor": 1_000_000_000}
    price, shares = D(100), D(10_000_000)
    cap = calculator.safe_conversion(
        **base,
        next_round_price_minor=price,
        valuation_cap_minor=500_000_000,
        discount_pct=D(20),
        pre_money_shares=shares,
    )
    assert (cap.rule, cap.conversion_price_minor, cap.shares) == ("cap", D(50), 200_000)
    assert cap.discounted_price_minor == D(80)
    discount = calculator.safe_conversion(
        **base,
        next_round_price_minor=price,
        valuation_cap_minor=900_000_000,
        discount_pct=D(30),
        pre_money_shares=shares,
    )
    assert (discount.rule, discount.conversion_price_minor, discount.shares) == ("discount", D(70), 142_857)
    plain = calculator.safe_conversion(**base, next_round_price_minor=price)
    assert (plain.rule, plain.shares, plain.ownership_pct) == ("round_price", 100_000, None)


def test_dist_t15_cap_table():
    table = calculator.cap_table([("Ada", D(6_000)), ("Sam", D(3_000)), ("Pool", D(1))], ("New", D(1_000)))
    assert abs(sum(r.pct_before for r in table.rows) - 100) < D("0.000001")
    assert abs(sum(r.pct_after for r in table.rows) - 100) < D("0.000001")
    assert (table.rows[-1].name, table.rows[-1].shares_before, table.total_after) == ("New", 0, D(10_001))


def test_dist_t16_losses_first():
    none = calculator.distribution(300_000, 400_000, D(50), [("a", D(10)), ("b", D(5))])
    assert none.total_minor == 0 and none.carry_forward_after_minor == 100_000
    assert [row.amount_minor for row in none.rows] == [0, 0]
    some = calculator.distribution(500_000, 100_000, D(50), [("a", D(10)), ("b", D(5))])
    assert [row.amount_minor for row in some.rows] == [20_000, 10_000] and some.carry_forward_after_minor == 0


@pytest.fixture
def call(db, fund_env):
    client = client_for(make_investor())
    return lambda mode, body: client.post(f"{API}/ledger/equity/{mode}", body, format="json")


def _holders(n, pct="0.5"):
    return [{"id": f"h{i}", "pct": pct} for i in range(n)]


def test_dist_t17_refused(call):
    ok = {"net_profit": 100, "ratio_pct": "50", "holders": _holders(2)}
    assert call("distribution", ok).status_code == 200
    assert fields(call("distribution", {**ok, "ratio_pct": 50.5})) == ["ratio_pct"]
    assert fields(call("distribution", {**ok, "net_profit": 1.5})) == ["net_profit"]
    assert fields(call("distribution", {**ok, "holders": _holders(201, "0.1")})) == ["holders"]
    assert fields(call("distribution", {**ok, "holders": []})) == ["holders"]
    assert fields(call("distribution", {**ok, "holders": _holders(1) * 2})) == ["holders"]
    assert fields(call("distribution", {**ok, "holders": _holders(3, "40")})) == ["holders"]
    assert fields(call("distribution", {**ok, "ratio_pct": "100.1"})) == ["ratio_pct"]
    safe = {"investment_amount": 100, "next_round_pre_money": 1000, "next_round_price": "10"}
    assert fields(call("safe_conversion", {**safe, "valuation_cap": 500})) == ["pre_money_shares"]
    assert fields(call("safe_conversion", {**safe, "pre_money_shares": "50"})) == ["next_round_price"]
    assert fields(call("cap_table", {"holders": [{"name": "a", "shares": "1"}] * 2})) == ["holders"]
    assert fields(call("cap_table", {"holders": [{"name": "a", "shares": "0"}]})) == ["holders"]
    assert code(call("option_pool", {})) == (404, "not_found")


def test_dist_t18_writes_nothing(call):
    before = AuditLog.objects.count()
    body = {"pre_money_valuation": 400_000_000, "investment_amount": 100_000_000, "shares_outstanding": "3000000"}
    with CaptureQueriesContext(connection) as queries:
        first = call("priced_round", body)
    assert not [q for q in queries if q["sql"].split()[0] in ("INSERT", "UPDATE", "DELETE")]
    assert AuditLog.objects.count() == before
    assert first.json()["price_per_share_minor"] == "133.3333333333" and first.json()["investor_pct"] == "20.000000"
    assert first.json()["new_shares"] == "750000"
    assert call("priced_round", body).content == first.content
    from crowdraise.contracts.tests.helpers import make_api

    assert make_api("web").post(f"{API}/ledger/equity/priced_round", body, format="json").status_code == 401


def test_dist_calculator_is_fast_enough():
    holders = [(f"h{i}", D("0.5")) for i in range(200)]
    started = time.perf_counter()
    calculator.distribution(10**15, 0, D("33.333333"), holders)
    assert time.perf_counter() - started < 0.05
