"""Consistency checks on a P&L report (DIST-F04, module rule 10). A flag never refuses the report: it holds the
report's allocations until an Admin has looked at them. `detail` is text without figures."""

from dataclasses import asdict, dataclass

from django.conf import settings

from crowdraise.distributions import constants as c
from crowdraise.distributions import periods
from crowdraise.distributions.models import PnLReport


@dataclass(frozen=True)
class Flag:
    code: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return asdict(self)


def _large(now: int, before: int) -> bool:
    """More than 50 % away from the previous value; anything at all when that value was 0."""
    return abs(now - before) * 2 > abs(before)


def _previous(report: PnLReport) -> PnLReport | None:
    before = periods.previous(periods.Period(report.frequency, report.period_start, report.period_end))
    return (
        PnLReport.objects.filter(
            startup_id=report.startup_id,
            frequency=report.frequency,
            currency=report.currency,
            period_start=before.start,
        )
        .exclude(status=c.REPORT_REJECTED)
        .first()
    )


def run(report: PnLReport) -> list[Flag]:
    flags = []
    if report.reported_net_minor is not None and report.reported_net_minor != report.net_profit_minor:
        flags.append(Flag("net_mismatch", "The net result entered is not revenue minus expenses."))
    if not report.notes.strip():
        previous = _previous(report)
        if previous is not None and (
            _large(report.revenue_minor, previous.revenue_minor)
            or _large(report.net_profit_minor, previous.net_profit_minor)
        ):
            flags.append(Flag("large_change", "Revenue or net result changed by more than half since the last period."))
    if report.attachment is None and report.revenue_minor > settings.PNL_ATTACHMENT_REQUIRED_ABOVE_MINOR:
        flags.append(Flag("attachment_missing", "Revenue this high needs a supporting document."))
    return flags
