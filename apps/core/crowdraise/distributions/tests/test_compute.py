# mypy: ignore-errors
"""DIST-T19 … DIST-T28: working out distributions (F03)."""

import threading

import pytest
from django.db import connection

from crowdraise.contracts.models import Contract
from crowdraise.distributions import services
from crowdraise.distributions.models import Distribution, LossCarryForward, LossEntry, PnLReport
from crowdraise.distributions.tests.support import (
    AFTER_Q1,
    AFTER_Q2,
    AFTER_Q3,
    API,
    Q1,
    Q2,
    Q3,
    admin,
    api,
    code,
    computed,
    entitled_contract,
    equity,
    notifications_for,
    report,
    revenue,
    rows,
    send_report,
    startup_of,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _carry(startup):
    return LossCarryForward.objects.get(startup=startup).balance_minor


def test_dist_t19_two_investors(dcc, clock):
    dist = computed(dcc, clock)
    assert [r.amount_minor for r in rows(dist)] == [50_000, 25_000]
    assert dist.distributable_minor == 75_000 and dist.status == "computed"
    assert dist.workings["formula"] == "m8.6-v1" and dist.workings["carry_after_minor"] == 0
    assert notifications_for(dist.startup.owner, "distribution.computed").count() == 1


def test_dist_t20_thirds_add_up(dcc, clock):
    startup = startup_of()
    for _ in range(3):
        entitled_contract(dcc, startup, equity("33.33", "100.00"))
    clock.move_to(AFTER_Q1)
    dist = Distribution.objects.get(pnl_report=report(dcc, startup, Q1, 1_000_001, 0))
    amounts = [r.amount_minor for r in rows(dist)]
    assert sum(amounts) == dist.distributable_minor and max(amounts) - min(amounts) <= 1
    assert abs(sum(r.exact_amount for r in rows(dist)) - dist.distributable_minor) <= 1


def test_dist_t21_losses_carry_forward(dcc, clock):
    startup = startup_of()
    entitled_contract(dcc, startup)
    carry = []
    for when, period, rev, exp in (
        (AFTER_Q1, Q1, 0, 400_000),
        (AFTER_Q2, Q2, 300_000, 0),
        (AFTER_Q3, Q3, 500_000, 0),
    ):
        clock.move_to(when)
        report(dcc, startup, period, rev, exp, notes="Seasonal business.")
        carry.append(_carry(startup))
    assert carry == [400_000, 100_000, 0]
    dist = Distribution.objects.get()
    assert dist.pnl_report.period_start == Q3[0]
    assert dist.workings["profit_after_losses_minor"] == 400_000 and dist.distributable_minor == 20_000


def test_dist_t22_revenue_share_in_a_loss(dcc, clock):
    startup = startup_of()
    entitled_contract(dcc, startup, revenue("2.00"))
    clock.move_to(AFTER_Q1)
    dist = Distribution.objects.get(pnl_report=report(dcc, startup, Q1, 1_000_000, 3_000_000))
    assert dist.distributable_minor == 20_000 and _carry(startup) == 2_000_000


def test_dist_t23_mixed_instruments(dcc, clock):
    startup = startup_of()
    a = entitled_contract(dcc, startup, equity("10.00", "50.00"))
    b = entitled_contract(dcc, startup, equity("10.00", "20.00"))
    share = entitled_contract(dcc, startup, revenue("1.00"))
    safe = entitled_contract(dcc, startup, {"instrument": "safe", "valuation_cap": 500_000_000})
    clock.move_to(AFTER_Q1)
    dist = Distribution.objects.get(pnl_report=report(dcc, startup, Q1, 3_000_000, 2_000_000))
    amounts = {r.contract_id: r.amount_minor for r in rows(dist)}
    assert amounts == {a.pk: 50_000, b.pk: 20_000, share.pk: 30_000} and safe.pk not in amounts


def test_dist_t24_replayed(dcc, clock):
    dist = computed(dcc, clock)
    for _ in range(3):
        assert services.compute(dist.pnl_report) == dist
    assert Distribution.objects.count() == 1 and LossEntry.objects.count() == 1
    startup = startup_of()
    clock.move_to(AFTER_Q1)
    clock.move_to("2027-02-15")
    entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q1)
    loss = report(dcc, startup, Q1, 0, 500)
    for _ in range(3):
        assert services.compute(loss) is None
    assert _carry(startup) == 500


@pytest.mark.django_db(transaction=True)
def test_dist_t25_concurrent(dcc, clock, settings):
    settings.PNL_ADMIN_REVIEW = True
    startup = startup_of()
    entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q2)
    first = report(dcc, startup, Q1, 0, 400_000)
    second = report(dcc, startup, Q2, 1_000_000, 0, notes="Launch quarter.")
    PnLReport.objects.update(status="accepted")
    errors = []

    def work(row):
        try:
            services.compute(PnLReport.objects.get(pk=row.pk))
        except Exception as exc:  # noqa: BLE001 - reported below
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=work, args=(row,)) for row in (second, first, second)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    entries = {e.report_id: (e.before_minor, e.after_minor) for e in LossEntry.objects.all()}
    assert entries == {first.pk: (0, 400_000), second.pk: (400_000, 0)}
    assert Distribution.objects.get().distributable_minor == 30_000


def test_dist_t26_earlier_period_too_late(dcc, clock):
    startup = startup_of()
    entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q2)
    report(dcc, startup, Q2, 1, 0)
    assert code(send_report(dcc, startup, Q1, 1, 0)) == (409, "later_period_computed")


def test_dist_waits_for_an_earlier_undecided_period(dcc, clock, settings):
    startup = startup_of()
    entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q2)
    settings.PNL_ADMIN_REVIEW = True
    waiting = report(dcc, startup, Q1, 0, 400_000)
    settings.PNL_ADMIN_REVIEW = False
    report(dcc, startup, Q2, 1_000_000, 0, notes="Launch quarter.")
    assert not Distribution.objects.exists()
    from crowdraise.distributions.tests.support import post

    body = {"decision": "accept"}
    assert post(dcc, admin(["payouts"]), f"/admin/pnl/{waiting.pk}/decision", body, admin=True).status_code == 200
    assert Distribution.objects.get().distributable_minor == 30_000


def test_dist_t27_not_included(dcc, clock):
    startup = startup_of()
    kept = entitled_contract(dcc, startup)
    ended = entitled_contract(dcc, startup)
    clock.move_to(AFTER_Q1)
    entitled_contract(dcc, startup)  # active only after the quarter ended
    Contract.objects.filter(pk=ended.pk).update(status="TERMINATED")
    dist = Distribution.objects.get(pnl_report=report(dcc, startup, Q1, 1_000_000, 0))
    assert [r.contract_id for r in rows(dist)] == [kept.pk]


def test_dist_t28_who_sees_what(dcc, clock, stranger):
    dist = computed(dcc, clock)
    a, b = rows(dist)
    path = f"{API}/distributions/{dist.pk}"
    founder = api(dist.startup.owner).get(path).json()
    assert founder["distributable_minor"] == 75_000 and len(founder["allocations"]) == 2 and founder["workings"]
    boss = api(admin(["payouts"]), admin=True).get(path).json()
    assert boss["viewer_role"] == "admin" and len(boss["allocations"]) == 2
    for row in (a, b):
        body = api(row.investor).get(path).json()
        assert [x["id"] for x in body["allocations"]] == [str(row.pk)]
        assert body["my_amount_minor"] == row.amount_minor
        assert body["distributable_minor"] is None and body["workings"] is None and body["payment"] is None
        listed = api(row.investor).get(f"{API}/distributions?role=investor").json()["results"]
        assert [(x["id"], x["my_amount_minor"]) for x in listed] == [(str(dist.pk), row.amount_minor)]
    assert code(api(stranger).get(path)) == (404, "not_found")
    assert code(api(admin(["monitoring"]), admin=True).get(path)) == (404, "not_found")
    assert api(stranger).get(f"{API}/distributions").json()["results"] == []
    mine = api(dist.startup.owner).get(f"{API}/distributions?startup_id={dist.startup_id}&role=founder").json()
    assert mine["results"][0]["distributable_minor"] == 75_000
    assert api(dist.startup.owner).get(f"{API}/distributions?role=investor").json()["results"] == []
