# mypy: ignore-errors
"""DIST-F03: distribution computation and reading (DIST-T19 … T28)."""

import threading
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from django.db import connection

from crowdraise.contracts.models import Contract
from crowdraise.distributions import computation as services
from crowdraise.distributions.models import (
    Distribution,
    DistributionAllocation,
    LossCarryForward,
    PnLReport,
)
from crowdraise.events.models import OutboxEvent

from .support import (
    API,
    NOW,
    Q1,
    Q2,
    Q3,
    REVENUE,
    admin,
    api,
    assert_balanced,
    at,
    drain,
    entitled_contract,
    equity,
    investors_on,
    make_investor,
    notifications_for,
    post,
    quarter,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def amounts(distribution: Distribution) -> list[int]:
    rows = distribution.allocations.order_by("contract__created_at", "contract_id")
    return [a.amount_minor for a in rows]


def carry() -> int:
    return LossCarryForward.objects.get().balance_minor


def test_dist_t19_two_investors_each_get_their_share(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [equity("10.00"), equity("5.00")])
    assert quarter(dcc, startup).status_code == 201

    distribution = Distribution.objects.get()
    assert (distribution.status, distribution.distributable_minor) == ("computed", 75_000)
    assert amounts(distribution) == [50_000, 25_000]
    assert distribution.workings["formula_version"] == "m8.6-v1"
    assert notifications_for(startup.owner, "distribution.computed").count() == 1
    assert OutboxEvent.objects.filter(type="distribution.computed").count() == 1


def test_dist_t20_three_thirds_sum_exactly(dcc: Any) -> None:
    third = {**REVENUE, "profit_share_pct": "33.33"}
    startup, _ = investors_on(dcc, [third, third, third])
    quarter(dcc, startup, net=100)

    distribution = Distribution.objects.get()
    assert distribution.distributable_minor == 100
    assert amounts(distribution) == [34, 33, 33]
    assert distribution.allocations.first().exact_amount == Decimal("33.33")


def test_dist_t21_losses_carry_forward_and_offset_profit(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, Q1, -400_000)
    assert (carry(), Distribution.objects.count()) == (400_000, 0)
    quarter(dcc, startup, Q2, 300_000)
    assert (carry(), Distribution.objects.count()) == (100_000, 0)
    quarter(dcc, startup, Q3, 500_000)

    distribution = Distribution.objects.get()
    assert carry() == 0
    assert distribution.workings["base_minor"] == 400_000
    assert amounts(distribution) == [20_000]


def test_dist_t22_revenue_share_pays_in_a_loss_period(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [REVENUE])
    with at(NOW):
        post(
            dcc,
            startup.owner,
            f"/startups/{startup.pk}/pnl",
            {
                "period_start": Q1[0],
                "period_end": Q1[1],
                "currency": "USD",
                "revenue_minor": 1_000_000,
                "expenses_minor": 3_000_000,
            },
        )
    assert amounts(Distribution.objects.get()) == [50_000]
    assert carry() == 2_000_000


def test_dist_t23_each_instrument_has_its_own_formula(dcc: Any) -> None:
    safe = {"instrument": "safe", "valuation_cap": 1_000_000_000}
    startup, contracts = investors_on(dcc, [equity("10.00", "50.00"), equity("10.00", "20.00"), REVENUE, safe])
    quarter(dcc, startup)

    assert amounts(Distribution.objects.get()) == [50_000, 20_000, 50_000]
    assert not DistributionAllocation.objects.filter(contract=contracts[3]).exists()


@pytest.mark.parametrize("net", [1_000_000, -1_000_000])
def test_dist_t24_replays_never_move_the_carry_twice(dcc: Any, net: int) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, net=net)
    before = (Distribution.objects.count(), carry())

    for _ in range(3):
        with dcc(execute=True):
            services.compute(PnLReport.objects.get())
    drain(dcc)

    assert (Distribution.objects.count(), carry()) == before
    assert before == ((1, 0) if net > 0 else (0, 1_000_000))


def test_dist_t25_reports_wait_for_earlier_periods(dcc: Any, settings: Any) -> None:
    settings.PNL_ADMIN_REVIEW = True
    startup, _ = investors_on(dcc, [equity()])
    first = quarter(dcc, startup, Q1, -400_000).json()
    second = quarter(dcc, startup, Q2, 1_000_000).json()
    reviewer = admin(["payouts"])

    def decide(report_id: str, decision: str) -> None:
        body = {"decision": decision, "reason": "Checked against the accounts."}
        assert post(dcc, reviewer, f"/admin/pnl/{report_id}/decision", body, admin=True).status_code == 200

    decide(second["id"], "accept")
    assert not Distribution.objects.exists()  # Q1 is still under review
    decide(first["id"], "accept")
    assert Distribution.objects.get().workings["base_minor"] == 600_000


def test_dist_t25_a_rejected_earlier_period_releases_the_wait(dcc: Any, settings: Any) -> None:
    settings.PNL_ADMIN_REVIEW = True
    startup, _ = investors_on(dcc, [equity()])
    first = quarter(dcc, startup, Q1, -400_000).json()
    second = quarter(dcc, startup, Q2, 1_000_000).json()
    reviewer = admin(["payouts"])
    for report_id, decision in ((second["id"], "accept"), (first["id"], "reject")):
        body = {"decision": decision, "reason": "Checked against the accounts."}
        post(dcc, reviewer, f"/admin/pnl/{report_id}/decision", body, admin=True)

    assert Distribution.objects.get().workings["base_minor"] == 1_000_000


@pytest.mark.django_db(transaction=True)
def test_dist_t25_concurrent_computes_apply_the_carry_once_and_in_order(dcc: Any, settings: Any) -> None:
    settings.PNL_ADMIN_REVIEW = True
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, Q1, -400_000)
    quarter(dcc, startup, Q2, 1_000_000)
    PnLReport.objects.update(status="accepted")
    reports = list(PnLReport.objects.order_by("-period_start"))
    errors: list[Exception] = []

    def run(report: PnLReport) -> None:
        try:
            services.compute(report)
        except Exception as exc:  # surfaced below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(r,)) for r in reports]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert errors == []
    assert (carry(), Distribution.objects.count()) == (0, 1)
    assert Distribution.objects.get().workings["base_minor"] == 600_000


def test_dist_t26_no_report_for_a_period_before_a_computed_one(dcc: Any) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, Q2)
    with at(datetime(2027, 7, 11, tzinfo=UTC)):
        response = post(
            dcc,
            startup.owner,
            f"/startups/{startup.pk}/pnl",
            {
                "period_start": Q1[0],
                "period_end": Q1[1],
                "currency": "USD",
                "revenue_minor": 0,
                "expenses_minor": 5,
            },
        )
    assert (response.status_code, response.json()["error"]["code"]) == (409, "later_period_computed")


def test_dist_t27_late_and_terminated_contracts_get_nothing(dcc: Any, settings: Any) -> None:
    settings.PNL_ADMIN_REVIEW = True
    startup, (kept, ended) = investors_on(dcc, [equity(), equity()])
    with at(datetime(2027, 4, 3, tzinfo=UTC)):
        late = entitled_contract(dcc, startup, equity())
    report_id = quarter(dcc, startup).json()["id"]
    Contract.objects.filter(pk=ended.pk).update(status="TERMINATED")
    body = {"decision": "accept"}
    post(dcc, admin(["payouts"]), f"/admin/pnl/{report_id}/decision", body, admin=True)

    assert list(DistributionAllocation.objects.values_list("contract_id", flat=True)) == [kept.pk]
    assert late.pk != kept.pk


def test_dist_t27_a_period_before_every_contract_carries_no_loss(dcc: Any) -> None:
    with at(datetime(2027, 4, 3, tzinfo=UTC)):  # activated after Q1 ended
        from .support import make_startup

        startup = make_startup()
        entitled_contract(dcc, startup, equity())
    quarter(dcc, startup, Q1, -400_000)

    assert not LossCarryForward.objects.exclude(balance_minor=0).exists()


def test_dist_t28_each_reader_sees_only_their_part(dcc: Any) -> None:
    startup, (one, two) = investors_on(dcc, [equity("10.00"), equity("5.00")])
    quarter(dcc, startup)
    distribution = Distribution.objects.get()
    url = f"{API}/distributions/{distribution.pk}"
    listing = f"{API}/distributions?startup_id={startup.pk}"

    for reader in (api(startup.owner), api(admin(["payouts"]), admin=True)):
        data = reader.get(url).json()
        assert data["distributable_minor"] == 75_000
        assert [a["amount_minor"] for a in data["allocations"]] == [50_000, 25_000]

    for contract, mine, other in ((one, 50_000, two), (two, 25_000, one)):
        client = api(contract.investor)
        for data in (client.get(url).json(), client.get(f"{listing}&role=investor").json()["results"][0]):
            assert [a["amount_minor"] for a in data["allocations"]] == [mine]
            assert "distributable_minor" not in data and "workings" not in data
            assert str(other.investor_id) not in str(data) and "75000" not in str(data)

    stranger = api(make_investor())
    assert stranger.get(url).status_code == 404
    assert stranger.get(f"{listing}&role=founder").json()["results"] == []
    assert api(startup.owner).get(f"{listing}&role=founder").json()["results"][0]["id"] == str(distribution.pk)
    assert_balanced()
