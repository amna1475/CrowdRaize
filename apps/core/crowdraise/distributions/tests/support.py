# mypy: ignore-errors
"""Shared setup for the DIST module tests (docs/14-dist/tests/README.md §1).

Contracts are funded through FUND and activated through CNTR. Tests run under `time_machine`: contracts are made at
`ACTIVATED`, reports are sent at `NOW` for the quarter `Q1` between them.
"""

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import time_machine

from crowdraise.contracts import services as contract_services
from crowdraise.contracts.models import Contract
from crowdraise.deals.models import Deal, DealStatus, DealSummary
from crowdraise.files.models import Document
from crowdraise.funding.tests.support import (  # noqa: F401 - re-exported for the DIST tests
    LUMP,
    ONE,
    advance,
    api,
    assert_balanced,
    drain,
    make_founder,
    make_investor,
    notifications_for,
    pay,
)
from crowdraise.milestones.tests.support import admin, post, to_active  # noqa: F401
from crowdraise.startups.models import Startup

API = "/api/v1"
ACTIVATED = datetime(2027, 1, 5, 12, tzinfo=UTC)
NOW = datetime(2027, 4, 10, 12, tzinfo=UTC)
Q1 = ("2027-01-01", "2027-03-31")
EQUITY = {"instrument": "equity", "equity_pct": "10.00"}
EQUITY_DIST = {**EQUITY, "distribution_frequency": "quarterly", "distribution_ratio_pct": "50.00"}
REVENUE = {
    "instrument": "revenue_share",
    "profit_share_pct": "5.00",
    "distribution_frequency": "quarterly",
    "distribution_ratio_pct": "50.00",
}


@contextmanager
def at(moment: datetime):
    with time_machine.travel(moment, tick=True):
        yield


def make_startup(founder: Any = None) -> Startup:
    founder = founder or make_founder()
    return Startup.objects.create(
        owner=founder, name="Acme", slug=f"acme-{uuid.uuid4().hex[:8]}", industry="saas", stage="seed"
    )


def entitled_contract(dcc: Any, startup: Startup, terms: dict | None = None, investor: Any = None) -> Contract:
    """An ACTIVE contract on `startup` with these distribution terms in its signed snapshot."""
    investor = investor or make_investor()
    deal = Deal.objects.create(startup=startup, founder=startup.owner, investor=investor, status=DealStatus.AGREED)
    DealSummary.objects.create(
        deal=deal,
        version=1,
        status=DealSummary.Status.CONFIRMED,
        terms={**LUMP, **(EQUITY_DIST if terms is None else terms)},
        fee_rates=ONE,
        source_hash="h",
        created_by_party="founder",
    )
    contract = contract_services.create_from_deal(deal, actor=None)
    drain(dcc)
    contract = advance(dcc, contract)
    pay(dcc, contract)
    return to_active(dcc, contract)


def body(period: tuple[str, str] = Q1, revenue: Any = 2_000_000, expenses: Any = 1_000_000, **extra: Any) -> dict:
    return {
        "period_start": period[0],
        "period_end": period[1],
        "currency": "USD",
        "revenue_minor": revenue,
        "expenses_minor": expenses,
        **extra,
    }


def report(dcc: Any, startup: Startup, *, user: Any = None, key: str | None = "new", **kw: Any):
    """`POST /startups/{id}/pnl` with a fresh key, then drain."""
    return post(dcc, user or startup.owner, f"/startups/{startup.pk}/pnl", body(**kw), key=key)


def document(owner: Any, *, scan: str = "clean", kind: str = "pnl_attachment") -> Document:
    return Document.objects.create(
        owner=owner,
        kind=kind,
        filename="pnl.pdf",
        s3_key=f"test/{uuid.uuid4()}",
        declared_mime="application/pdf",
        mime="application/pdf",
        size=1024,
        upload_status="uploaded",
        scan_status=scan,
    )


Q2 = ("2027-04-01", "2027-06-30")
Q3 = ("2027-07-01", "2027-09-30")
AFTER = {Q1: NOW, Q2: datetime(2027, 7, 10, 12, tzinfo=UTC), Q3: datetime(2027, 10, 10, 12, tzinfo=UTC)}


def investors_on(dcc: Any, terms: list[dict], startup: Startup | None = None) -> tuple[Startup, list[Contract]]:
    """A startup with one ACTIVE contract per entry of `terms`, in that order, activated at `ACTIVATED`."""
    with at(ACTIVATED):
        startup = startup or make_startup()
        return startup, [entitled_contract(dcc, startup, t) for t in terms]


def quarter(dcc: Any, startup: Startup, period: tuple[str, str] = Q1, net: int = 1_000_000, **kw: Any):
    """Report `period` just after it ends with this net profit (negative: a loss)."""
    with at(AFTER[period]):
        return report(dcc, startup, period=period, revenue=max(net, 0), expenses=max(-net, 0), **kw)


def equity(pct: str = "10.00", ratio: str = "50.00") -> dict:
    return {**EQUITY_DIST, "equity_pct": pct, "distribution_ratio_pct": ratio}


def computed(dcc: Any, *pcts: str, net: int = 1_000_000):
    """A `computed` distribution of one equity contract per percentage (default 10% and 5%)."""
    from crowdraise.distributions.models import Distribution

    startup, contracts = investors_on(dcc, [equity(p) for p in (pcts or ("10.00", "5.00"))])
    assert quarter(dcc, startup, net=net).status_code == 201
    return Distribution.objects.get(startup=startup), contracts


def allocation(contract: Contract):
    from crowdraise.distributions.models import DistributionAllocation

    return DistributionAllocation.objects.get(contract=contract)


def refreshed(row: Any):
    row.refresh_from_db()
    return row


def approve(dcc: Any, distribution: Any, user: Any = None, **kw: Any):
    return post(dcc, user or distribution.startup.owner, f"/distributions/{distribution.pk}/approve", **kw)


def settle(dcc: Any, payment_request_id: str, how: str = "simulate_success", **kw: Any) -> None:
    """Drive the fake payer and drain what follows."""
    from crowdraise.payments.testing import fake_payments

    with dcc(execute=True):
        assert getattr(fake_payments, how)(payment_request_id, **kw).delivered_status == 200
    drain(dcc)


def funded(dcc: Any, distribution: Any):
    """Approve and pay: `executing` (or further, once the batch runs)."""
    assert approve(dcc, distribution).status_code == 200
    settle(dcc, refreshed(distribution).funding_provider_ref)
    return refreshed(distribution)
