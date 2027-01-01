"""Founder reminders before a P&L report is late (DIST-F01): 7 days and 1 day before period end + grace."""

import logging
from datetime import datetime, timedelta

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


def _window(days_left: int) -> int | None:
    """The reminder window (7 or 1) that `days_left` before the due date falls in."""
    far, near = c.REMINDER_DAYS
    if near < days_left <= far:
        return far
    return near if 0 <= days_left <= near else None


def _remind(startup: Startup, frequency: str, now: datetime) -> int:
    today, sent = now.date(), 0
    grace = timedelta(days=settings.PNL_GRACE_DAYS)
    period = periods.period_for(today, frequency)
    while period.end + grace >= today:
        due = period.end + grace
        window = _window((due - today).days)
        owed = window is not None and entitlements.for_startup(startup, frequency=frequency, on=period.end)
        reported = (
            PnLReport.objects.filter(startup=startup, frequency=frequency, period_start=period.start)
            .exclude(status=c.PNL_REJECTED)
            .exists()
        )
        if owed and not reported:
            with transaction.atomic():
                notify(
                    startup.owner_id,
                    "pnl.due_reminder",
                    body=f"Your P&L report for {period.start} to {period.end} is due on {due}.",
                    payload={"startup_id": str(startup.pk)},
                    path=f"/startups/{startup.pk}/pnl",
                    dedupe_key=f"pnl.due:{startup.pk}:{frequency}:{period.start}:{window}",
                )
            sent += 1
        period = periods.previous(period, frequency)
    return sent


def process(now: datetime | None = None) -> dict[str, int]:
    """One idempotent run over every startup with an active contract; safe to repeat."""
    now = now or timezone.now()
    stats = {"checked": 0, "due": 0, "errors": 0}
    ids = Contract.objects.filter(status=cc.ACTIVE).values_list("startup_id", flat=True).distinct()
    for startup in Startup.objects.filter(pk__in=ids):
        stats["checked"] += 1
        try:
            for frequency in {e.frequency for e in entitlements.for_startup(startup)}:
                stats["due"] += _remind(startup, frequency, now)
        except Exception:
            stats["errors"] += 1
            logger.exception("distributions.reminder_failed", extra={"startup_id": str(startup.pk)})
    logger.info("distributions.pnl_reminders", extra=stats)
    return stats
