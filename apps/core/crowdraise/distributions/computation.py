"""Turning accepted P&L reports into exact amounts owed (DIST-F03, spec §8 M8.6, module rules 12 and 13)."""

import logging
from decimal import Decimal, localcontext
from typing import Any

from django.db import transaction

from crowdraise import events
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.distributions import calculator, entitlements, payout_holds
from crowdraise.distributions import constants as c
from crowdraise.distributions.entitlements import Entitlement
from crowdraise.distributions.models import (
    Distribution,
    DistributionAllocation,
    LossCarryForward,
    LossEntry,
    PnLReport,
)
from crowdraise.notifications import notify

logger = logging.getLogger(__name__)

_HUNDRED = Decimal(100)
# Contracts that owe a distribution when the report is computed.
_PAYING = (cc.ACTIVE, cc.DISPUTED)


def exact_amount(report: PnLReport, entitlement: Entitlement, carry_minor: int) -> Decimal:
    """One contract's unrounded entitlement in minor units. One formula per instrument."""
    with localcontext() as ctx:
        ctx.prec = calculator.PRECISION
        if entitlement.ratio_pct is None:  # revenue share: no ratio, losses do not reduce it
            return Decimal(report.revenue_minor) * entitlement.share_pct / _HUNDRED
        base = Decimal(max(0, report.net_profit_minor - carry_minor))
        return base * entitlement.ratio_pct / _HUNDRED * entitlement.share_pct / _HUNDRED


def compute(report: PnLReport) -> Distribution | None:
    """Compute every accepted report of this report's series that is now due, oldest first; returns this report's
    distribution (None when nothing is owed, or it still waits for an earlier period). Safe to repeat."""
    series: dict[str, Any] = {
        "startup_id": report.startup_id,
        "currency": report.currency,
        "frequency": report.frequency,
    }
    with transaction.atomic():
        LossCarryForward.objects.get_or_create(**series)
        carry = LossCarryForward.objects.select_for_update().get(**series)
        waiting = (
            PnLReport.objects.filter(**series)
            .exclude(status=c.PNL_REJECTED)
            .filter(loss_entry__isnull=True)
            .select_related("startup")
            .order_by("period_start")
        )
        for item in list(waiting):
            if item.status != c.PNL_ACCEPTED:
                break  # an earlier period under review holds back the later ones
            _compute_one(item, carry)
    return Distribution.objects.filter(pnl_report_id=report.pk).first()


def _compute_one(report: PnLReport, carry: LossCarryForward) -> None:
    before = carry.balance_minor
    # A loss counts only for a period some distribution contract covered; an older one would eat investors' money.
    covered = entitlements.for_startup(
        report.startup, frequency=report.frequency, statuses=cc.STATES, on=report.period_end
    )
    covered = [e for e in covered if e.contract.currency == report.currency]
    after = calculator.carry_after(report.net_profit_minor, before) if covered else before
    LossEntry.objects.create(report=report, before_minor=before, after_minor=after)
    carry.balance_minor, carry.updated_by_report = after, report
    carry.save(update_fields=["balance_minor", "updated_by_report", "updated_at"])

    owed = [e for e in covered if e.contract.status in _PAYING]
    exact = [exact_amount(report, e, before) for e in owed]
    total, cents = calculator.split_exact(exact)
    if not total:
        return
    distribution = Distribution.objects.create(
        pnl_report=report,
        startup=report.startup,
        currency=report.currency,
        distributable_minor=total,
        workings={
            "formula_version": c.FORMULA_VERSION,
            "carry_before_minor": before,
            "carry_after_minor": after,
            "base_minor": max(0, report.net_profit_minor - before),
        },
    )
    DistributionAllocation.objects.bulk_create(
        DistributionAllocation(
            distribution=distribution,
            contract=e.contract,
            investor_id=e.contract.investor_id,
            share=e.share_pct,
            ratio_pct=e.ratio_pct,
            exact_amount=amount.quantize(Decimal("1e-10")),
            amount_minor=minor,
        )
        for e, amount, minor in zip(owed, exact, cents, strict=True)
        if minor
    )
    _announce(distribution)
    _hold_suspicious(distribution, report)


def _hold_suspicious(distribution: Distribution, report: PnLReport) -> None:
    """A flagged report holds every allocation; a disputed contract holds its own (module rule 10)."""
    for row in distribution.allocations.select_related("contract").order_by("contract__created_at", "contract_id"):
        if report.flags:
            payout_holds.create(
                scope=c.SCOPE_ALLOCATION,
                target_id=row.pk,
                source=c.SOURCE_PNL_FLAG,
                reason="The P&L report failed a consistency check.",
                reason_code=",".join(flag["code"] for flag in report.flags)[:60],
            )
        if row.contract.status == cc.DISPUTED:
            payout_holds.create(
                scope=c.SCOPE_ALLOCATION,
                target_id=row.pk,
                source=c.SOURCE_DISPUTE,
                reason="The contract is in dispute.",
            )


def _announce(distribution: Distribution) -> None:
    payload = {"distribution_id": str(distribution.pk), "startup_id": str(distribution.startup_id)}
    audit.record(
        actor=None,
        action="distribution.computed",
        target_type="distribution",
        target_id=distribution.pk,
        data=payload,
    )
    events.emit("distribution.computed", payload, dedupe_key=f"distribution.computed:{distribution.pk}")
    notify(
        distribution.startup.owner_id,
        "distribution.computed",
        body="Your distribution is ready to review.",
        payload=payload,
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.computed:{distribution.pk}",
    )
