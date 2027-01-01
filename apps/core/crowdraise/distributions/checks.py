"""P&L consistency checks run on submission (DIST-F04, module rule 10). Flag texts hold no figures."""

from dataclasses import asdict, dataclass
from decimal import Decimal

from django.conf import settings

from crowdraise.distributions import constants as c
from crowdraise.distributions import periods
from crowdraise.distributions.models import PnLReport

_HALF = Decimal("0.5")


@dataclass(frozen=True)
class Flag:
    code: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _jumped(now: int, before: int) -> bool:
    """Changed by more than 50% of the previous value (from 0, any change counts)."""
    return abs(now - before) > _HALF * abs(before)


def _previous(report: PnLReport) -> PnLReport | None:
    period = periods.previous(periods.period_for(report.period_start, report.frequency), report.frequency)
    return (
        PnLReport.objects.filter(
            startup_id=report.startup_id,
            frequency=report.frequency,
            currency=report.currency,
            period_start=period.start,
        )
        .exclude(status=c.PNL_REJECTED)
        .first()
    )


def run(report: PnLReport) -> list[Flag]:
    flags = []
    if report.reported_net_minor is not None and report.reported_net_minor != report.net_profit_minor:
        flags.append(Flag("net_mismatch", "The entered net profit is not revenue minus expenses."))
    before = _previous(report)
    if (
        before is not None
        and not report.notes.strip()
        and (
            _jumped(report.revenue_minor, before.revenue_minor)
            or _jumped(report.net_profit_minor, before.net_profit_minor)
        )
    ):
        flags.append(Flag("large_change", "A large change from the previous period, with no notes."))
    if report.attachment_id is None and report.revenue_minor > settings.PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR:
        flags.append(Flag("attachment_missing", "Revenue of this size needs a supporting document."))
    return flags
