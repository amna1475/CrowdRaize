from typing import ClassVar

from django.conf import settings
from django.db import models

from crowdraise.distributions import constants as c
from crowdraise.platform.models import BaseModel


class PnLReport(BaseModel):
    """One startup's revenue and expenses for one calendar period. `net_profit_minor` is always computed."""

    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="pnl_reports")
    frequency = models.CharField(max_length=10, choices=[(v, v) for v in c.FREQUENCIES])
    period_start = models.DateField()
    period_end = models.DateField()
    currency = models.CharField(max_length=3)
    revenue_minor = models.BigIntegerField()
    expenses_minor = models.BigIntegerField()
    net_profit_minor = models.BigIntegerField()
    reported_net_minor = models.BigIntegerField(null=True, blank=True)
    attachment = models.ForeignKey("files.Document", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=[(v, v) for v in c.PNL_STATUSES], default=c.PNL_SUBMITTED)
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    review_reason = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    flags = models.JSONField(default=list, blank=True)  # DIST-F04 consistency checks

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["startup", "frequency", "period_start", "currency"],
                condition=~models.Q(status=c.PNL_REJECTED),
                name="pnl_one_per_period",
            ),
            models.CheckConstraint(
                condition=models.Q(revenue_minor__gte=0, expenses_minor__gte=0), name="pnl_amounts_not_negative"
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [models.Index(fields=["startup", "-period_start"])]


class LossCarryForward(BaseModel):
    """The loss still to be offset for one reporting series (startup, currency, frequency)."""

    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="+")
    currency = models.CharField(max_length=3)
    frequency = models.CharField(max_length=10, choices=[(v, v) for v in c.FREQUENCIES])
    balance_minor = models.BigIntegerField(default=0)
    updated_by_report = models.ForeignKey(PnLReport, null=True, on_delete=models.PROTECT, related_name="+")

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["startup", "currency", "frequency"], name="loss_carry_one_per_series"),
            models.CheckConstraint(condition=models.Q(balance_minor__gte=0), name="loss_carry_not_negative"),
        ]


class LossEntry(BaseModel):
    """How one report moved the carry. Its existence is what makes computation idempotent per report."""

    report = models.OneToOneField(PnLReport, on_delete=models.PROTECT, related_name="loss_entry")
    before_minor = models.BigIntegerField()
    after_minor = models.BigIntegerField()


class Distribution(BaseModel):
    pnl_report = models.OneToOneField(PnLReport, on_delete=models.PROTECT, related_name="distribution")
    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="distributions")
    currency = models.CharField(max_length=3)
    distributable_minor = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=[(v, v) for v in c.DISTRIBUTION_STATUSES], default=c.COMPUTED)
    workings = models.JSONField(default=dict)
    funding_link_url = models.CharField(max_length=500, blank=True)
    funding_provider_ref = models.CharField(max_length=100, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    processing_cost_minor = models.BigIntegerField(default=0)  # paid by the founder on top of the total (DIST-A24)
    funding_attempt = models.PositiveIntegerField(default=0)
    funding_charge_id = models.CharField(max_length=100, blank=True)
    payment_started_at = models.DateTimeField(null=True, blank=True)
    funded_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(distributable_minor__gte=0), name="dist_total_not_negative"),
        ]


class DistributionAllocation(BaseModel):
    distribution = models.ForeignKey(Distribution, on_delete=models.PROTECT, related_name="allocations")
    contract = models.ForeignKey("contracts.Contract", on_delete=models.PROTECT, related_name="+")
    investor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    share = models.DecimalField(max_digits=28, decimal_places=10)  # equity_pct or profit_share_pct
    ratio_pct = models.DecimalField(max_digits=28, decimal_places=10, null=True, blank=True)
    exact_amount = models.DecimalField(max_digits=28, decimal_places=10)
    amount_minor = models.BigIntegerField()
    status = models.CharField(max_length=10, choices=[(v, v) for v in c.ALLOCATION_STATUSES], default=c.PENDING)
    waiting_reason = models.CharField(max_length=60, blank=True)
    # Set while a transfer is being made or its outcome is unknown; no hold or correction can start then (F06).
    transfer_started_at = models.DateTimeField(null=True, blank=True)
    transfer_ref = models.CharField(max_length=100, blank=True)
    key_version = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["distribution", "contract"], name="allocation_one_per_contract"),
            models.CheckConstraint(condition=models.Q(amount_minor__gte=0), name="allocation_not_negative"),
        ]


class PayoutHold(BaseModel):
    """A stop on one payment (or on a user's payouts) until an Admin releases or corrects it."""

    scope = models.CharField(max_length=30, choices=[(v, v) for v in c.HOLD_SCOPES])
    target_id = models.UUIDField()
    source = models.CharField(max_length=20, choices=[(v, v) for v in c.HOLD_SOURCES])
    reason = models.TextField()
    reason_code = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=10, choices=[(v, v) for v in c.HOLD_STATUSES], default=c.HOLD_ACTIVE)
    original_amount_minor = models.BigIntegerField(null=True, blank=True)
    corrected_amount_minor = models.BigIntegerField(null=True, blank=True)
    dispute_id = models.UUIDField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True)

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["scope", "target_id", "source"],
                condition=models.Q(status=c.HOLD_ACTIVE),
                name="payout_hold_one_active",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [models.Index(fields=["scope", "target_id", "status"])]


class DistributionRefund(BaseModel):
    """Money returned to the founder because a correction lowered an amount after it was funded (DIST-A15)."""

    distribution = models.ForeignKey(Distribution, on_delete=models.PROTECT, related_name="refunds")
    allocation = models.ForeignKey(DistributionAllocation, on_delete=models.PROTECT, related_name="refunds")
    hold = models.ForeignKey(PayoutHold, on_delete=models.PROTECT, related_name="+")
    amount_minor = models.BigIntegerField()
    status = models.CharField(max_length=10, choices=[(v, v) for v in c.REFUND_STATUSES], default=c.REFUND_PENDING)
    provider_ref = models.CharField(max_length=100, blank=True)
    key_version = models.PositiveIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(amount_minor__gt=0), name="dist_refund_positive"),
        ]


class ReconciliationRun(BaseModel):
    """One comparison of the ledger with the provider's balances (DIST-F07). Never edited; a rerun adds a row."""

    run_date = models.DateField()
    status = models.CharField(max_length=12, choices=[(v, v) for v in c.RUN_STATUSES])
    mismatches = models.JSONField(
        default=list, blank=True
    )  # {account, ledger_minor, provider_minor} or {account, error}
    checked = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    finished_at = models.DateTimeField()
    trigger = models.CharField(max_length=10, choices=[(v, v) for v in c.RUN_TRIGGERS])

    class Meta(BaseModel.Meta):
        ordering = ("-created_at",)
        indexes: ClassVar[list[models.Index]] = [models.Index(fields=["run_date"])]
