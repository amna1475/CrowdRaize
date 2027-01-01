"""P&L submission and Admin review (DIST-F01)."""

import logging
from datetime import date
from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.distributions import checks, entitlements, periods
from crowdraise.distributions import constants as c
from crowdraise.distributions.access import ATTACHMENT_KIND, not_found, parse_id
from crowdraise.distributions.models import PnLReport
from crowdraise.files import services as files
from crowdraise.files.models import Document
from crowdraise.notifications import notify
from crowdraise.platform.errors import DomainError
from crowdraise.startups.models import Startup

logger = logging.getLogger(__name__)


def invalid(field: str, message: str) -> DomainError:
    return DomainError("validation_error", "Some fields are invalid.", 400, {"fields": {field: [message]}})


def _period_taken() -> DomainError:
    return DomainError("pnl_period_exists", "A report for this period already exists.", 409)


def _attachment(user: User, document_id: UUID | None) -> Document | None:
    if document_id is None:
        return None
    try:
        document = files.require_clean(document_id, user)
    except DomainError:
        raise invalid("attachment_id", "This file is not available.") from None
    if document.kind != ATTACHMENT_KIND or document.owner_id != user.pk:
        raise invalid("attachment_id", "Upload the file as a P&L attachment of your own.")
    return document


def _period(start: date, end: date) -> str:
    frequency = periods.frequency_of(start, end)
    if frequency is None:
        raise invalid("period_end", "Report a whole calendar month, quarter or year.")
    if end >= timezone.now().date():
        raise invalid("period_end", "This period has not ended yet.")
    return frequency


def submit(user: User, startup_id: str, data: dict[str, Any]) -> PnLReport:
    """Store the founder's report. Accepted at once unless `PNL_ADMIN_REVIEW` is on."""
    with transaction.atomic():
        startup = Startup.objects.filter(pk=parse_id(startup_id), owner=user).first()
        if startup is None:
            raise not_found()
        start, end = data["period_start"], data["period_end"]
        frequency = _period(start, end)
        entitled = entitlements.for_startup(startup, frequency=frequency)
        if not entitled:
            raise DomainError(
                "no_distribution_contract",
                "No active contract needs a report for this kind of period.",
                409,
            )
        if data["currency"] not in {e.contract.currency for e in entitled}:
            raise invalid("currency", "Use the currency of your contracts.")
        later = PnLReport.objects.filter(
            startup=startup,
            frequency=frequency,
            currency=data["currency"],
            period_start__gt=start,
            loss_entry__isnull=False,
        )
        if later.exists():
            raise DomainError(
                "later_period_computed", "A later period was already computed, so this one cannot be added.", 409
            )
        attachment = _attachment(user, data.get("attachment_id"))
        try:
            with transaction.atomic():
                report = PnLReport.objects.create(
                    startup=startup,
                    frequency=frequency,
                    period_start=start,
                    period_end=end,
                    currency=data["currency"],
                    revenue_minor=data["revenue_minor"],
                    expenses_minor=data["expenses_minor"],
                    net_profit_minor=data["revenue_minor"] - data["expenses_minor"],
                    reported_net_minor=data.get("reported_net_minor"),
                    attachment=attachment,
                    notes=data.get("notes", ""),
                    submitted_by=user,
                )
        except IntegrityError:
            raise _period_taken() from None
        report.flags = [flag.as_dict() for flag in checks.run(report)]
        report.save(update_fields=["flags", "updated_at"])
        audit.record(
            actor=user,
            action="pnl.submitted",
            target_type="pnl_report",
            target_id=report.pk,
            data={"startup_id": str(startup.pk), "frequency": frequency},
        )
        events.emit("pnl.submitted", _payload(report), dedupe_key=f"pnl.submitted:{report.pk}")
        if not settings.PNL_ADMIN_REVIEW:
            _accept(report)
    return report


def _payload(report: PnLReport) -> dict[str, str]:
    return {"report_id": str(report.pk), "startup_id": str(report.startup_id)}


def _accept(report: PnLReport) -> None:
    """Mark accepted, emit `pnl.accepted` and tell the entitled investors, in the caller's transaction."""
    report.status = c.PNL_ACCEPTED
    report.save(update_fields=["status", "reviewer", "review_reason", "reviewed_at", "updated_at"])
    events.emit("pnl.accepted", _payload(report), dedupe_key=f"pnl.accepted:{report.pk}")
    investors = {
        e.contract.investor_id
        for e in entitlements.for_startup(report.startup, frequency=report.frequency, on=report.period_end)
    }
    for investor_id in investors:
        notify(
            investor_id,
            "pnl.submitted",
            body=f"A new P&L report for {report.period_start} to {report.period_end} is available.",
            payload=_payload(report),
            path=f"/startups/{report.startup_id}/pnl",
            dedupe_key=f"pnl.submitted:{report.pk}:{investor_id}",
        )


def decide(report_id: str, *, actor: User, decision: str, reason: str) -> PnLReport:
    """An Admin accepts or rejects a submitted report."""
    text = reason.strip()
    if decision == "reject" and not c.REASON_MIN <= len(text) <= c.REASON_MAX:
        raise invalid("reason", f"{c.REASON_MIN} to {c.REASON_MAX} characters.")
    with transaction.atomic():
        report = PnLReport.objects.select_for_update().filter(pk=parse_id(report_id)).first()
        if report is None:
            raise not_found()
        if report.status != c.PNL_SUBMITTED:
            raise DomainError(
                "invalid_status_transition", "This report was already decided.", 409, {"status": report.status}
            )
        report.reviewer, report.review_reason, report.reviewed_at = actor, text, timezone.now()
        if decision == "accept":
            _accept(report)
        else:
            report.status = c.PNL_REJECTED
            report.save(update_fields=["status", "reviewer", "review_reason", "reviewed_at", "updated_at"])
            events.emit("pnl.rejected", _payload(report), dedupe_key=f"pnl.rejected:{report.pk}")
        audit.record(
            actor=actor,
            action="pnl.decided",
            target_type="pnl_report",
            target_id=report.pk,
            data={"startup_id": str(report.startup_id)},
            reason=text or None,
            before={"status": c.PNL_SUBMITTED},
            after={"status": report.status},
        )
    return report
