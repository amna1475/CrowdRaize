"""Who may read a startup's P&L reports: its founder, an admin with the payouts permission, and investors while
they hold a contract that has not ended (accepted reports only). Everyone else is told nothing exists."""

from uuid import UUID

from django.db.models import QuerySet

from crowdraise.accounts.models import User
from crowdraise.auth.models import effective_permissions
from crowdraise.auth.permissions import admin_profile_of
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation, PnLReport
from crowdraise.files.models import Document
from crowdraise.platform.errors import DomainError
from crowdraise.startups.models import Startup

ATTACHMENT_KIND = "pnl_attachment"


def not_found() -> DomainError:
    return DomainError("not_found", "Not found.", 404)


def parse_id(value: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise not_found() from None


def is_payouts_admin(user: User) -> bool:
    profile = admin_profile_of(user)
    return profile is not None and profile.deactivated_at is None and c.ADMIN_AREA in effective_permissions(profile)


def holds_contract(user: User, startup_id: UUID) -> bool:
    return Contract.objects.filter(investor=user, startup_id=startup_id).exclude(status__in=cc.TERMINAL).exists()


def readable_reports(user: User, startup_id: UUID) -> QuerySet[PnLReport]:
    """The startup's reports this user may see; 404 when they may see none at all."""
    owner_id = Startup.objects.filter(pk=startup_id).values_list("owner_id", flat=True).first()
    reports = PnLReport.objects.filter(startup_id=startup_id)
    if owner_id is None:
        raise not_found()
    if owner_id == user.pk or is_payouts_admin(user):
        return reports
    if holds_contract(user, startup_id):
        return reports.filter(status=c.PNL_ACCEPTED)
    raise not_found()


def readable_report(user: User, report_id: str) -> PnLReport:
    pk = parse_id(report_id)
    startup_id = PnLReport.objects.filter(pk=pk).values_list("startup_id", flat=True).first()
    if startup_id is None:
        raise not_found()
    report = readable_reports(user, startup_id).filter(pk=pk).first()
    if report is None:
        raise not_found()
    return report


def can_read_attachment(user: User, document: Document) -> bool:
    for report in PnLReport.objects.filter(attachment_id=document.pk):
        try:
            readable_report(user, str(report.pk))
        except DomainError:
            continue
        return True
    return False


def sees_everything(user: User, distribution: Distribution) -> bool:
    """The founder and payouts admins see every row; an investor only their own."""
    return distribution.startup.owner_id == user.pk or is_payouts_admin(user)


def readable_distributions(user: User, role: str) -> QuerySet[Distribution]:
    rows = Distribution.objects.select_related("startup", "pnl_report")
    if is_payouts_admin(user):
        return rows
    if role == "founder":
        return rows.filter(startup__owner=user)
    own = DistributionAllocation.objects.filter(investor=user).values("distribution_id")
    return rows.filter(pk__in=own)


def readable_distribution(user: User, distribution_id: str) -> Distribution:
    pk = parse_id(distribution_id)
    found = (
        readable_distributions(user, "founder").filter(pk=pk).first()
        or readable_distributions(user, "investor").filter(pk=pk).first()
    )
    if found is None:
        raise not_found()
    return found
