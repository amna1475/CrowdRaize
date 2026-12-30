"""Working out a distribution from an accepted report (DIST-F03, spec §8 M8.6, D-11).

One formula per instrument: equity gives `max(0, net − carried losses) × ratio × equity %` of each contract, a revenue
share gives `revenue × share %`, everything else gives nothing. The exact amounts are turned into cents once, so the
allocations always add up to the total.

Reports of one series (startup, frequency, currency) are computed in period order under the lock of the series'
`LossCarryForward` row. A `LossEntry` marks a report as done, also when nobody gets anything.
"""

import logging
from decimal import Decimal
from uuid import UUID

from django.db import transaction
from django.db.models import Q, QuerySet, Sum

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.distributions import calculator, entitlements, payout_holds
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import (
    Distribution,
    DistributionAllocation,
    LossCarryForward,
    LossEntry,
    PnLReport,
)
from crowdraise.distributions.reports import is_payouts_admin, not_found
from crowdraise.notifications import notify
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)
TEN_PLACES = Decimal("0.0000000001")


def _carry(report: PnLReport) -> LossCarryForward:
    """The series' carried losses, locked for this transaction."""
    series = {"startup_id": report.startup_id, "currency": report.currency, "frequency": report.frequency}
    LossCarryForward.objects.get_or_create(**series)
    return LossCarryForward.objects.select_for_update().get(**series)


def compute(report: PnLReport) -> Distribution | None:
    """Compute `report` and any earlier or waiting report of its series. Idempotent. None when nobody is owed anything
    or when an earlier period still waits for its admin decision (that decision computes this report too)."""
    with transaction.atomic():
        carry = _carry(report)
        waiting = (
            PnLReport.objects.filter(startup_id=report.startup_id, frequency=report.frequency, currency=report.currency)
            .exclude(status=c.REPORT_REJECTED)
            .filter(loss_entry__isnull=True)
            .select_related("startup")
            .order_by("period_start")
        )
        for item in waiting:
            if item.status != c.REPORT_ACCEPTED:
                break
            _compute_one(item, carry)
    return Distribution.objects.filter(pnl_report=report).first()


def _compute_one(report: PnLReport, carry: LossCarryForward) -> None:
    before = carry.balance_minor
    after = calculator.carry_after(report.net_profit_minor, before)
    LossEntry.objects.create(report=report, before_minor=before, after_minor=after)
    carry.balance_minor, carry.updated_by_report = after, report
    carry.save(update_fields=["balance_minor", "updated_by_report", "updated_at"])

    entitled = entitlements.for_startup(
        report.startup, frequency=report.frequency, on=report.period_end, statuses=(cc.ACTIVE, cc.DISPUTED)
    )
    entitled = [e for e in entitled if e.contract.currency == report.currency]
    base = calculator.equity_base(report.net_profit_minor, before)
    exact = [
        calculator.equity_share(base, e.ratio_pct, e.share_pct)
        if e.ratio_pct is not None
        else calculator.revenue_share(report.revenue_minor, e.share_pct)
        for e in entitled
    ]
    total, cents = calculator.split_exact(exact)
    if total == 0:
        logger.info("distributions.nothing_to_distribute", extra={"report_id": str(report.pk)})
        return
    distribution = Distribution.objects.create(
        startup=report.startup,
        pnl_report=report,
        currency=report.currency,
        distributable_minor=total,
        workings={
            "formula": c.FORMULA_VERSION,
            "revenue_minor": report.revenue_minor,
            "net_profit_minor": report.net_profit_minor,
            "carry_before_minor": before,
            "carry_after_minor": after,
            "profit_after_losses_minor": base,
        },
    )
    allocations = DistributionAllocation.objects.bulk_create(
        [
            DistributionAllocation(
                distribution=distribution,
                contract=e.contract,
                investor_id=e.contract.investor_id,
                share=e.share_pct,
                ratio_pct=e.ratio_pct,
                exact_amount=x.quantize(TEN_PLACES),
                amount_minor=amount,
            )
            for e, x, amount in zip(entitled, exact, cents, strict=True)
            if amount > 0
        ]
    )
    ids = {"distribution_id": str(distribution.pk), "startup_id": str(report.startup_id)}
    audit.record(
        actor=None,
        action="distribution.computed",
        target_type="distribution",
        target_id=distribution.pk,
        data={**ids, "report_id": str(report.pk), "allocations": len(allocations), "formula": c.FORMULA_VERSION},
    )
    events.emit("distribution.computed", ids, dedupe_key=f"distribution.computed:{distribution.pk}")
    notify(
        report.startup.owner_id,
        "distribution.computed",
        body="Your distribution is ready to review.",
        payload=ids,
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.computed:{distribution.pk}",
    )
    _hold_flagged(report, allocations)
    logger.info(
        "distributions.computed",
        extra={"distribution_id": str(distribution.pk), "allocations": len(allocations)},
    )


def _hold_flagged(report: PnLReport, allocations: list[DistributionAllocation]) -> None:
    """F04: a flagged report holds every allocation; a disputed contract holds its own."""
    codes = ",".join(flag["code"] for flag in report.flags)
    for allocation in allocations:
        if codes:
            payout_holds.create(
                scope=c.SCOPE_ALLOCATION,
                target_id=allocation.pk,
                source=c.SRC_FLAG,
                reason="The profit and loss report needs a check before this is paid.",
                reason_code=codes,
            )
        if allocation.contract.status == cc.DISPUTED:
            payout_holds.create(
                scope=c.SCOPE_ALLOCATION,
                target_id=allocation.pk,
                source=c.SRC_DISPUTE,
                reason="The contract has an open dispute.",
            )


# --- reading ---------------------------------------------------------------------------------------------------------


def visible_to(user: User, role: str | None = None) -> QuerySet[Distribution]:
    """Distributions of the founder's startups or with an allocation of the investor; an admin with the payouts
    permission sees all. `role` narrows it to one side."""
    if is_payouts_admin(user):
        return Distribution.objects.all()
    mine = Q()
    if role in (None, "founder"):
        mine |= Q(startup__owner=user)
    if role in (None, "investor"):
        mine |= Q(pk__in=DistributionAllocation.objects.filter(investor=user).values("distribution_id"))
    return Distribution.objects.filter(mine)


def get(user: User, distribution_id: UUID) -> Distribution:
    found = visible_to(user).select_related("startup", "pnl_report").filter(pk=distribution_id).first()
    if found is None:
        raise not_found()
    return found


def owned(user: User, distribution_id: UUID) -> Distribution:
    """The distribution when `user` owns its startup. An investor in it gets 403, anyone else 404."""
    found = get(user, distribution_id)
    if found.startup.owner_id != user.pk:
        raise DomainError("forbidden_role", "Only the founder can do this.", 403)
    return found


def allocations_for(user: User, distribution: Distribution) -> QuerySet[DistributionAllocation]:
    rows = distribution.allocations.select_related("contract", "investor").order_by("created_at", "id")
    if distribution.startup.owner_id == user.pk or is_payouts_admin(user):
        return rows
    return rows.filter(investor=user)


def refresh_total(distribution: Distribution) -> None:
    """Keep the total equal to the sum of the allocations (a correction changed one)."""
    total = distribution.allocations.aggregate(total=Sum("amount_minor"))["total"] or 0
    distribution.distributable_minor = int(total)
    distribution.save(update_fields=["distributable_minor", "updated_at"])
