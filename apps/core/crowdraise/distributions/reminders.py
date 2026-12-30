"""P&L reminders to founders (DIST-F01, module rule 3, DIST-A5): once in the week and once on the last day before a
report is due (period end + `PNL_GRACE_DAYS`), and only while no report exists for that period."""

import logging
from datetime import UTC, datetime, time, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.distributions import constants as c
from crowdraise.distributions import entitlements, periods
from crowdraise.distributions.models import PnLReport
from crowdraise.notifications import notify
from crowdraise.startups.models import Startup

logger = logging.getLogger(__name__)


def _window(now: datetime, due_at: datetime) -> int | None:
    """Which reminder is current: 7 in the days before the last one, 1 on the last day, None outside both."""
    if not due_at - timedelta(days=max(c.REMINDER_DAYS)) <= now < due_at:
        return None
    return min(days for days in c.REMINDER_DAYS if now >= due_at - timedelta(days=days))


def process(now: datetime | None = None) -> int:
    """Hourly sweep; returns how many reminders were due (repeats are dropped by the dedupe key)."""
    now = now or timezone.now()
    due_now: list[tuple[periods.Period, int]] = []
    for frequency in c.FREQUENCIES:
        period = periods.previous(periods.period_for(now.astimezone(UTC).date(), frequency))
        due_at = datetime.combine(period.end + timedelta(days=settings.PNL_GRACE_DAYS), time.max, tzinfo=UTC)
        window = _window(now, due_at)
        if window is not None:
            due_now.append((period, window))
    if not due_now:
        return 0
    sent = 0
    startup_ids = Contract.objects.filter(status=cc.ACTIVE).values_list("startup_id", flat=True).distinct()
    for startup in Startup.objects.filter(pk__in=startup_ids).order_by("pk"):
        for period, window in due_now:
            try:
                sent += _remind(startup, period, window)
            except Exception:
                logger.exception("distributions.pnl_reminder_failed", extra={"startup_id": str(startup.pk)})
    return sent


def _remind(startup: Startup, period: periods.Period, window: int) -> int:
    if not entitlements.for_startup(startup, frequency=period.frequency, on=period.end):
        return 0
    reported = PnLReport.objects.filter(startup=startup, frequency=period.frequency, period_start=period.start)
    if reported.exclude(status=c.REPORT_REJECTED).exists():
        return 0
    due = (period.end + timedelta(days=settings.PNL_GRACE_DAYS)).isoformat()
    with transaction.atomic():
        notify(
            startup.owner_id,
            "pnl.due_reminder",
            body=f"The P&L report of {startup.name} for {period.start.isoformat()} to {period.end.isoformat()} "
            f"is due by {due}.",
            payload={
                "startup_id": str(startup.pk),
                "frequency": period.frequency,
                "period_start": period.start.isoformat(),
            },
            path=f"/startups/{startup.pk}/pnl",
            dedupe_key=f"pnl.due:{startup.pk}:{period.frequency}:{period.start.isoformat()}:{window}",
        )
    return 1
