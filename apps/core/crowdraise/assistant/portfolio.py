"""The startups an investor may ask about (ASST-F01, module rule 3). Every tool call is checked here."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

import structlog

from crowdraise.contracts import constants as contract_states
from crowdraise.contracts.models import Contract
from crowdraise.deals.models import Deal, DealStatus
from crowdraise.platform.errors import DomainError

NOT_IN_PORTFOLIO = "I can only discuss startups in your portfolio."
logger = structlog.get_logger(__name__)
CONTRACT, DEAL = "contract", "deal"
# ASST-A2: `contracted` deals are covered by their contract, `abandoned` ones are over.
DEALS_IN_PROGRESS = (DealStatus.OPEN, DealStatus.SUMMARY_PENDING, DealStatus.AGREED, DealStatus.CONTRACTING)


@dataclass(frozen=True)
class PortfolioStartup:
    id: UUID
    name: str
    basis: str  # contract | deal


def allowed_startups(investor: Any) -> list[PortfolioStartup]:
    """Startups with a non-terminal contract or a deal in progress, by name. A contract outranks a deal."""
    contracts = (
        Contract.objects.filter(investor=investor)
        .exclude(status__in=contract_states.TERMINAL)
        .values_list("startup_id", "startup__name")
    )
    deals = Deal.objects.filter(investor=investor, status__in=DEALS_IN_PROGRESS).values_list(
        "startup_id", "startup__name"
    )
    found = {pk: PortfolioStartup(pk, name, DEAL) for pk, name in deals}
    found.update({pk: PortfolioStartup(pk, name, CONTRACT) for pk, name in contracts})
    return sorted(found.values(), key=lambda s: (s.name.lower(), str(s.id)))


def require(investor: Any, startup_id: UUID, tool: str) -> PortfolioStartup:
    for startup in allowed_startups(investor):
        if startup.id == startup_id:
            return startup
    logger.warning("assistant.tool_refused", tool=tool, user_id=str(investor.pk), startup_id=str(startup_id))
    raise DomainError("not_in_portfolio", NOT_IN_PORTFOLIO, 403, {"tool": tool})
