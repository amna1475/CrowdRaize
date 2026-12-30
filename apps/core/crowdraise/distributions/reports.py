"""P&L reports: submission, admin decision and who may read them (DIST-F01, FR8.1.3)."""

import logging
from datetime import date
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.audit.pii import assert_no_pii
from crowdraise.auth.models import effective_permissions
from crowdraise.auth.permissions import admin_profile_of
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.distributions import checks, entitlements, periods
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import LossEntry, PnLReport
from crowdraise.files import storage
from crowdraise.files.models import Document
from crowdraise.notifications import notify
from crowdraise.platform.errors import DomainError
from crowdraise.startups.models import Startup

logger = logging.getLogger(__name__)


def invalid(field: str, message: str) -> DomainError:
    return DomainError("validation_error", "Some fields are invalid.", 400, {"fields": {field: [message]}})


def not_found() -> DomainError:
    return DomainError("not_found", "Not found.", 404)


def checked_reason(reason: str, *, field: str = "reason", low: int = c.REASON_MIN, high: int = c.REASON_MAX) -> str:
    text = (reason or "").strip()
    if not low <= len(text) <= high:
        raise invalid(field, f"Enter {low} to {high} characters.")
    return text


def admin_reason(reason: str) -> str:
    """An Admin's reason goes into the audit log, which refuses personal data, so say so here."""
    text = checked_reason(reason)
    try:
        assert_no_pii(text)
    except ValueError:
        raise invalid("reason", "Leave out email addresses.") from None
    return text


# --- reading ---------------------------------------------------------------------------------------------------------


def is_payouts_admin(user: User) -> bool:
    profile = admin_profile_of(user)
    return profile is not None and profile.deactivated_at is None and c.ADMIN_AREA in effective_permissions(profile)


def _invested(user: User) -> QuerySet[Contract]:
    """The investor's signed contracts that have not ended. A draft gives no view of the startup's figures."""
    return Contract.objects.filter(investor=user, status__in=cc.COMMITTED)


def visible_to(user: User) -> QuerySet[PnLReport]:
    """The founder's own reports; accepted reports of startups the investor holds a live contract with; an admin
    with the payouts permission sees all."""
    if is_payouts_admin(user):
        return PnLReport.objects.all()
    return PnLReport.objects.filter(
        Q(startup__owner=user)
        | Q(status=c.REPORT_ACCEPTED, startup_id__in=_invested(user).values_list("startup_id", flat=True))
    )


def for_startup(user: User, startup_id: UUID) -> QuerySet[PnLReport]:
    """The reports of one startup the user may see; 404 when the startup's reports are none of their business."""
    startup = Startup.objects.filter(pk=startup_id).first()
    if startup is None or not (
        startup.owner_id == user.pk or is_payouts_admin(user) or _invested(user).filter(startup=startup).exists()
    ):
        raise not_found()
    return visible_to(user).filter(startup=startup).select_related("attachment")


def get(user: User, report_id: UUID) -> PnLReport:
    report = visible_to(user).select_related("attachment", "startup").filter(pk=report_id).first()
    if report is None:
        raise not_found()
    return report


def can_read_attachment(user: User, document: Document) -> bool:
    """File access rule for `pnl_attachment`: whoever may read the report may read its attachment."""
    return visible_to(user).filter(attachment=document).exists()


# --- submitting ------------------------------------------------------------------------------------------------------


def _checked_period(start: date, end: date) -> periods.Period:
    frequency = periods.frequency_of(start, end)
    if frequency is None:
        raise invalid("period_end", "Choose a whole calendar month, quarter or year.")
    if end >= timezone.now().date():
        raise invalid("period_end", "This period has not ended yet.")
    return periods.Period(frequency, start, end)


def _checked_attachment(user: User, attachment_id: UUID | None) -> Document | None:
    if attachment_id is None:
        return None
    try:
        document = storage.require_clean(attachment_id, user)
    except DomainError as exc:
        text = "The file is still being checked or was refused." if exc.code == "file_not_ready" else "Unknown file."
        raise invalid("attachment_id", text) from None
    if document.owner_id != user.pk or document.kind != c.ATTACHMENT_KIND:
        raise invalid("attachment_id", "Upload the file as a P&L attachment first.")
    return document


def submit(
    startup: Startup,
    user: User,
    *,
    period_start: date,
    period_end: date,
    currency: str,
    revenue_minor: int,
    expenses_minor: int,
    reported_net_minor: int | None = None,
    attachment_id: UUID | None = None,
    notes: str = "",
) -> PnLReport:
    """Record a report for one whole period. Accepted at once unless `PNL_ADMIN_REVIEW` is on (module rule 2)."""
    period = _checked_period(period_start, period_end)
    entitled = entitlements.for_startup(startup, frequency=period.frequency)
    if not entitled:
        raise DomainError(
            "no_distribution_contract",
            "No active contract of this startup asks for a report of this length.",
            409,
            {"frequency": period.frequency},
        )
    if currency not in {e.contract.currency for e in entitled}:
        raise invalid("currency", "Use the currency of your contracts.")
    attachment = _checked_attachment(user, attachment_id)
    try:
        with transaction.atomic():
            Startup.objects.select_for_update().get(pk=startup.pk)  # one submission of a startup at a time
            series = PnLReport.objects.filter(startup=startup, frequency=period.frequency, currency=currency)
            if series.filter(period_start=period.start).exclude(status=c.REPORT_REJECTED).exists():
                raise _exists()
            if LossEntry.objects.filter(report__in=series.filter(period_start__gt=period.start)).exists():
                raise DomainError(
                    "later_period_computed",
                    "A later period was already worked out, so an earlier one can't be added any more.",
                    409,
                )
            report = PnLReport(
                startup=startup,
                frequency=period.frequency,
                period_start=period.start,
                period_end=period.end,
                currency=currency,
                revenue_minor=revenue_minor,
                expenses_minor=expenses_minor,
                net_profit_minor=revenue_minor - expenses_minor,
                reported_net_minor=reported_net_minor,
                attachment=attachment,
                notes=notes.strip(),
                submitted_by=user,
            )
            report.flags = [flag.as_dict() for flag in checks.run(report)]
            report.save()
            audit.record(
                actor=user,
                action="pnl.submitted",
                target_type="pnl_report",
                target_id=report.pk,
                data={
                    "startup_id": str(startup.pk),
                    "frequency": report.frequency,
                    "period_start": report.period_start.isoformat(),
                    "flags": [flag["code"] for flag in report.flags],
                },
            )
            events.emit("pnl.submitted", _ids(report), dedupe_key=f"pnl.submitted:{report.pk}")
            if not settings.PNL_ADMIN_REVIEW:
                _accept(report)
    except IntegrityError:
        raise _exists() from None
    logger.info("distributions.pnl_submitted", extra={"report_id": str(report.pk), "status": report.status})
    return report


def _exists() -> DomainError:
    return DomainError("pnl_period_exists", "There is already a report for this period.", 409)


def _ids(report: PnLReport) -> dict[str, str]:
    return {"report_id": str(report.pk), "startup_id": str(report.startup_id)}


def _accept(report: PnLReport) -> None:
    """Inside the caller's transaction: accept, tell the entitled investors, and let F03 compute."""
    report.status = c.REPORT_ACCEPTED
    report.save(update_fields=["status", "reviewer", "review_reason", "decided_at", "updated_at"])
    events.emit("pnl.accepted", _ids(report), dedupe_key=f"pnl.accepted:{report.pk}")
    investors = {
        e.contract.investor_id
        for e in entitlements.for_startup(report.startup, frequency=report.frequency, statuses=(cc.ACTIVE, cc.DISPUTED))
    }
    for investor_id in sorted(investors):
        notify(
            investor_id,
            "pnl.submitted",
            body=f"{report.startup.name} published its results for {label(report)}.",
            payload=_ids(report),
            path=f"/startups/{report.startup_id}/pnl",
            dedupe_key=f"pnl.submitted:{report.pk}:{investor_id}",
        )


def label(report: PnLReport) -> str:
    return f"{report.period_start.isoformat()} to {report.period_end.isoformat()}"


# --- admin decision --------------------------------------------------------------------------------------------------


def decide(report_id: UUID, *, admin: User, decision: str, reason: str = "") -> PnLReport:
    """Accept or reject a `submitted` report (only used with `PNL_ADMIN_REVIEW=true`)."""
    if decision not in ("accept", "reject"):
        raise invalid("decision", "Choose accept or reject.")
    text = admin_reason(reason) if decision == "reject" or reason.strip() else ""
    with transaction.atomic():
        report = (
            PnLReport.objects.select_for_update(of=("self",)).select_related("startup").filter(pk=report_id).first()
        )
        if report is None:
            raise not_found()
        if report.status != c.REPORT_SUBMITTED:
            raise DomainError(
                "invalid_status_transition",
                "This report was already decided.",
                409,
                {"status": report.status},
            )
        report.reviewer, report.review_reason, report.decided_at = admin, text, timezone.now()
        if decision == "accept":
            _accept(report)
        else:
            report.status = c.REPORT_REJECTED
            report.save(update_fields=["status", "reviewer", "review_reason", "decided_at", "updated_at"])
            # Later reports of the series may have waited for this one (F03).
            events.emit("pnl.rejected", _ids(report), dedupe_key=f"pnl.rejected:{report.pk}")
            notify(
                report.startup.owner_id,
                "pnl.rejected",
                body=f"Your P&L report for {label(report)} was not accepted. Open it to see why, then send it again.",
                payload=_ids(report),
                path=f"/startups/{report.startup_id}/pnl",
                dedupe_key=f"pnl.rejected:{report.pk}",
            )
        audit.record(
            actor=admin,
            action=f"pnl.{'accepted' if decision == 'accept' else 'rejected'}",
            target_type="pnl_report",
            target_id=report.pk,
            before={"status": c.REPORT_SUBMITTED},
            after={"status": report.status},
            reason=text or None,
        )
    return report
