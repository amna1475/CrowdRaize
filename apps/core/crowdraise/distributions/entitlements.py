"""The only reader of distribution terms (DIST-F01, DIST-A3).

A contract gives its investor a share of a startup's results only when its **signed** terms say so: a revenue share
always, equity only with both `distribution_frequency` and `distribution_ratio_pct`. SAFEs and convertible notes give
nothing before they convert.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db.models import Min, Q

from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.distributions import constants as c
from crowdraise.startups.models import Startup

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Entitlement:
    contract: Contract
    instrument: str
    frequency: str
    ratio_pct: Decimal | None  # equity only
    share_pct: Decimal


def _pct(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and 0 < number <= 100 else None


def of_contract(contract: Contract) -> Entitlement | None:
    """What the contract's signed terms give the investor, or None."""
    terms = contract.terms_snapshot or {}
    instrument, frequency = terms.get("instrument"), terms.get("distribution_frequency")
    if instrument not in (c.EQUITY, c.REVENUE_SHARE) or frequency not in c.FREQUENCIES:
        return None
    if instrument == c.REVENUE_SHARE:
        share = _pct(terms.get("profit_share_pct"))
        return Entitlement(contract, instrument, frequency, None, share) if share is not None else None
    share, ratio = _pct(terms.get("equity_pct")), _pct(terms.get("distribution_ratio_pct"))
    if share is None or ratio is None:
        return None
    return Entitlement(contract, instrument, frequency, ratio, share)


def for_startup(
    startup: Startup,
    *,
    frequency: str | None = None,
    on: date | None = None,
    statuses: Sequence[str] = (cc.ACTIVE,),
) -> list[Entitlement]:
    """Entitled contracts of `startup` in `statuses`, oldest first. `on`: only contracts that had entered ACTIVE by the
    end of that day (UTC)."""
    contracts = Contract.objects.filter(startup=startup, status__in=list(statuses)).select_related("investor")
    if on is not None:
        end = datetime.combine(on + timedelta(days=1), time.min, tzinfo=UTC)
        contracts = contracts.annotate(
            activated_at=Min("transitions__created_at", filter=Q(transitions__to_status=cc.ACTIVE))
        ).filter(activated_at__lt=end)
    found = [of_contract(contract) for contract in contracts.order_by("created_at", "id")]
    return [e for e in found if e is not None and (frequency is None or e.frequency == frequency)]
