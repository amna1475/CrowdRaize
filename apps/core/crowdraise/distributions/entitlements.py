"""The only reader of a contract's signed distribution terms (DIST-A3).

Revenue share contracts always carry a distribution; equity contracts only when they were signed with both a
frequency and a ratio. SAFE and convertible notes never do before conversion.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db.models import Exists, OuterRef

from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract, ContractTransition
from crowdraise.distributions.constants import FREQUENCIES
from crowdraise.startups.models import Startup


@dataclass(frozen=True)
class Entitlement:
    contract: Contract
    instrument: str
    frequency: str
    ratio_pct: Decimal | None  # equity only
    share_pct: Decimal  # equity_pct, or profit_share_pct for revenue share


def _read(contract: Contract) -> Entitlement | None:
    terms = contract.terms_snapshot
    instrument = terms.get("instrument")
    frequency = terms.get("distribution_frequency")
    if frequency not in FREQUENCIES:
        return None
    ratio = None
    if instrument == "equity":
        share, ratio = terms.get("equity_pct"), terms.get("distribution_ratio_pct")
        if ratio is None:
            return None
    elif instrument == "revenue_share":
        share = terms.get("profit_share_pct")
    else:
        return None
    if share is None:
        return None
    return Entitlement(
        contract, instrument, frequency, None if ratio is None else Decimal(str(ratio)), Decimal(str(share))
    )


def for_startup(
    startup: Startup,
    *,
    frequency: str | None = None,
    statuses: Sequence[str] = (cc.ACTIVE,),
    on: date | None = None,
) -> list[Entitlement]:
    """Entitlements of the startup's contracts in `statuses`, oldest contract first (this order breaks rounding
    ties). `on` keeps only contracts that had become ACTIVE on or before that day (UTC)."""
    contracts = Contract.objects.filter(startup=startup, status__in=list(statuses))
    if on is not None:
        activated = ContractTransition.objects.filter(
            contract=OuterRef("pk"), to_status=cc.ACTIVE, created_at__date__lte=on
        )
        contracts = contracts.filter(Exists(activated))
    found = (_read(c) for c in contracts.order_by("created_at", "id"))
    return [e for e in found if e is not None and frequency in (None, e.frequency)]
