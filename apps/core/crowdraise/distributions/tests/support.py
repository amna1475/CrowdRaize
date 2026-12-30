# mypy: ignore-errors
"""Shared setup for the DIST module tests (docs/14-dist/tests/README.md §1).

Builds on FUND's and MILE's support modules: contracts are funded and activated through the real services, money moves
through the fake processor, and outbox events and Celery tasks (eager) run inside the test via `drain(dcc)`.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any
from unittest import mock

from crowdraise import payments
from crowdraise.contracts import services as contract_services
from crowdraise.contracts.models import Contract
from crowdraise.deals.models import Deal, DealStatus, DealSummary
from crowdraise.distributions import batch, funding, reconcile, reminders
from crowdraise.distributions.models import Distribution, DistributionAllocation, PayoutHold, PnLReport
from crowdraise.funding.tests.support import (  # noqa: F401 - re-exported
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
from crowdraise.milestones.tests.support import (  # noqa: F401 - re-exported
    API,
    admin,
    evidence_doc,
    milestone,
    onboarded,
    post,
    released,
    terms,
    to_active,
)
from crowdraise.payments.testing import fake_payments
from crowdraise.startups.models import Startup

Q1 = (date(2027, 1, 1), date(2027, 3, 31))
Q2 = (date(2027, 4, 1), date(2027, 6, 30))
Q3 = (date(2027, 7, 1), date(2027, 9, 30))
AFTER_Q1 = datetime(2027, 4, 5, 9, 0, tzinfo=UTC)
AFTER_Q2 = datetime(2027, 7, 5, 9, 0, tzinfo=UTC)
AFTER_Q3 = datetime(2027, 10, 5, 9, 0, tzinfo=UTC)
WHY = "I looked at the books and this is right."
CHALLENGE = "My share should be higher than this amount."


def startup_of(founder: Any = None) -> Startup:
    founder = founder or make_founder()
    return Startup.objects.create(
        owner=founder, name="Acme", slug=f"acme-{uuid.uuid4().hex[:10]}", industry="saas", stage="seed"
    )


def equity(pct: str = "10.00", ratio: str | None = "50.00", frequency: str | None = "quarterly") -> dict[str, Any]:
    out: dict[str, Any] = {"instrument": "equity", "equity_pct": pct}
    if ratio is not None:
        out["distribution_ratio_pct"] = ratio
    if frequency is not None:
        out["distribution_frequency"] = frequency
    return out


def revenue(pct: str = "2.00", frequency: str = "quarterly") -> dict[str, Any]:
    return {
        "instrument": "revenue_share",
        "profit_share_pct": pct,
        "distribution_frequency": frequency,
        "distribution_ratio_pct": "100.00",
    }


def entitled_contract(
    dcc: Any, startup: Startup, extra: dict[str, Any] | None = None, investor: Any = None
) -> Contract:
    """An ACTIVE contract, funded through FUND, with the given distribution terms in its signed snapshot."""
    investor = investor or make_investor()
    body = terms((1_000_000,), **(extra if extra is not None else equity()))
    deal = Deal.objects.create(startup=startup, founder=startup.owner, investor=investor, status=DealStatus.AGREED)
    DealSummary.objects.create(
        deal=deal,
        version=1,
        status=DealSummary.Status.CONFIRMED,
        terms=body,
        fee_rates=ONE,
        source_hash="h",
        created_by_party="founder",
    )
    contract = contract_services.create_from_deal(deal, actor=None)
    drain(dcc)
    contract = advance(dcc, contract)
    pay(dcc, contract)
    return to_active(dcc, contract)


def pnl_body(period: tuple[date, date], revenue_minor: Any, expenses_minor: Any, **kw: Any) -> dict[str, Any]:
    return {
        "period_start": period[0].isoformat(),
        "period_end": period[1].isoformat(),
        "currency": "USD",
        "revenue_minor": revenue_minor,
        "expenses_minor": expenses_minor,
        **kw,
    }


def send_report(dcc: Any, startup: Startup, period: tuple[date, date], rev: Any, exp: Any, *, key="new", **kw: Any):
    return post(dcc, startup.owner, f"/startups/{startup.pk}/pnl", pnl_body(period, rev, exp, **kw), key=key)


def report(dcc: Any, startup: Startup, period: tuple[date, date], rev: int, exp: int, **kw: Any) -> PnLReport:
    response = send_report(dcc, startup, period, rev, exp, **kw)
    assert response.status_code == 201, response.content
    return PnLReport.objects.get(pk=response.json()["id"])


def computed(
    dcc: Any, clock: Any, n_investors: int = 2, *, net: int = 1_000_000, onboard: bool = False, **kw: Any
) -> Distribution:
    """A startup with `n_investors` equity contracts (10 %, 5 %, 5 %, …; ratio 50 %) and a `computed` distribution."""
    startup = startup_of()
    for i in range(n_investors):
        contract = entitled_contract(dcc, startup, equity("10.00" if i == 0 else "5.00"))
        if onboard:
            onboarded(dcc, contract.investor)
    clock.move_to(AFTER_Q1)
    return Distribution.objects.get(pnl_report=report(dcc, startup, Q1, net + 2_000_000, 2_000_000, **kw))


def rows(distribution: Distribution) -> list[DistributionAllocation]:
    """Allocations, largest first (the 10 % investor is row 0)."""
    return list(distribution.allocations.select_related("investor", "contract").order_by("-amount_minor", "created_at"))


def approve(dcc: Any, distribution: Distribution, user: Any = None, **kw: Any):
    return post(dcc, user or distribution.startup.owner, f"/distributions/{distribution.pk}/approve", **kw)


def pay_in(dcc: Any, distribution: Distribution, *, run: bool = True) -> Distribution:
    """The founder's bank payment succeeds. `run=False` keeps `distribution.funded` undelivered."""
    distribution.refresh_from_db()
    if run:
        with dcc(execute=True):
            sent = fake_payments.simulate_success(distribution.funding_provider_ref)
        drain(dcc)
    else:
        with mock.patch("crowdraise.events.tasks.dispatch_event.delay"), dcc(execute=True):
            sent = fake_payments.simulate_success(distribution.funding_provider_ref)
    assert sent.delivered_status == 200
    distribution.refresh_from_db()
    return distribution


def funded(dcc: Any, distribution: Distribution, *, run: bool = False) -> Distribution:
    """Approved and paid → `executing`; the batch runs only with `run=True`."""
    response = approve(dcc, distribution)
    assert response.status_code == 200, response.content
    return pay_in(dcc, distribution, run=run)


def challenge(dcc: Any, allocation: DistributionAllocation, reason: str = CHALLENGE, user: Any = None):
    path = f"/distributions/{allocation.distribution_id}/allocations/{allocation.pk}/challenge"
    return post(dcc, user or allocation.investor, path, {"reason": reason})


def hold_of(allocation: DistributionAllocation) -> PayoutHold:
    return PayoutHold.objects.get(target_id=allocation.pk, status="active")


def run_batch(dcc: Any, distribution: Distribution) -> Distribution:
    with dcc(execute=True):
        batch.run(distribution.pk)
    drain(dcc)
    distribution.refresh_from_db()
    return distribution


def run_daily(dcc: Any, now: Any = None) -> None:
    """Pending allocations and both reminder sweeps (each safe to repeat)."""
    with dcc(execute=True):
        batch.run_pending()
        reminders.process(now)
        funding.remind_unpaid(now)
    drain(dcc)


def reconciled(dcc: Any) -> Any:
    with dcc(execute=True):
        run = reconcile.run()
    drain(dcc)
    return run


def provider_calls(method: str) -> list[dict[str, Any]]:
    return [kwargs for name, kwargs in payments.provider().calls if name == method]


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def fields(response: Any) -> list[str]:
    assert code(response) == (400, "validation_error"), response.content
    return sorted(response.json()["error"]["details"]["fields"])
