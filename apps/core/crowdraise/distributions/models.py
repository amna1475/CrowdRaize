from django.db import models
from django.db.models import F, Q

from crowdraise.distributions import constants as c
from crowdraise.platform.models import BaseModel


def _choices(values: tuple[str, ...]) -> list[tuple[str, str]]:
    return [(v, v) for v in values]


class PnLReport(BaseModel):
    """A founder's profit and loss report for one whole period (F01). `net_profit_minor` is always computed; what the
    founder typed is kept in `reported_net_minor` for the consistency checks (F04)."""

    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="pnl_reports")
    frequency = models.CharField(max_length=10, choices=_choices(c.FREQUENCIES))
    period_start = models.DateField()
    period_end = models.DateField()
    currency = models.CharField(max_length=3)
    revenue_minor = models.BigIntegerField()
    expenses_minor = models.BigIntegerField()
    net_profit_minor = models.BigIntegerField()
    reported_net_minor = models.BigIntegerField(null=True, blank=True)
    attachment = models.ForeignKey(
        "files.Document", on_delete=models.PROTECT, null=True, blank=True, related_name="pnl_reports"
    )
    notes = models.TextField(blank=True, max_length=c.NOTES_MAX)
    flags = models.JSONField(default=list, blank=True)  # [{code, detail}], never figures
    status = models.CharField(max_length=10, choices=_choices(c.REPORT_STATUSES), default=c.REPORT_SUBMITTED)
    submitted_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="+")
    reviewer = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    review_reason = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["startup", "frequency", "period_start", "currency"],
                condition=~Q(status=c.REPORT_REJECTED),
                name="pnl_one_report_per_period",
            ),
            models.CheckConstraint(
                condition=Q(revenue_minor__gte=0, expenses_minor__gte=0), name="pnl_amounts_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(net_profit_minor=F("revenue_minor") - F("expenses_minor")), name="pnl_net_is_computed"
            ),
            models.CheckConstraint(condition=Q(period_end__gt=F("period_start")), name="pnl_period_order"),
        ]
        indexes = [models.Index(fields=["startup", "-period_start"], name="pnl_startup_period")]

    def __str__(self) -> str:
        return f"P&L {self.startup_id} {self.period_start}..{self.period_end} ({self.status})"


class LossCarryForward(BaseModel):
    """Losses of earlier periods that still reduce future equity distributions, per reporting series (DIST-A4)."""

    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="loss_carry_forwards")
    currency = models.CharField(max_length=3)
    frequency = models.CharField(max_length=10, choices=_choices(c.FREQUENCIES))
    balance_minor = models.BigIntegerField(default=0)
    updated_by_report = models.ForeignKey(PnLReport, on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta(BaseModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["startup", "currency", "frequency"], name="loss_carry_one_per_series"),
            models.CheckConstraint(condition=Q(balance_minor__gte=0), name="loss_carry_non_negative"),
        ]

    def __str__(self) -> str:
        return f"losses {self.startup_id} {self.frequency}"


class LossEntry(BaseModel):
    """What one report did to the carried losses. Its existence is what makes `compute` run once per report."""

    report = models.OneToOneField(PnLReport, on_delete=models.PROTECT, related_name="loss_entry")
    before_minor = models.BigIntegerField()
    after_minor = models.BigIntegerField()

    class Meta(BaseModel.Meta):
        constraints = [
            models.CheckConstraint(condition=Q(before_minor__gte=0, after_minor__gte=0), name="loss_entry_non_negative")
        ]

    def __str__(self) -> str:
        return f"loss entry {self.report_id}"


class Distribution(BaseModel):
    """The money one accepted report gives to investors (F03), paid in by the founder (F05) and sent on (F06)."""

    startup = models.ForeignKey("startups.Startup", on_delete=models.PROTECT, related_name="distributions")
    pnl_report = models.OneToOneField(PnLReport, on_delete=models.PROTECT, related_name="distribution")
    currency = models.CharField(max_length=3)
    distributable_minor = models.BigIntegerField()  # always the sum of the allocations
    workings = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=_choices(c.STATUSES), default=c.COMPUTED)
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    # The founder's payment (F05)
    attempt = models.PositiveSmallIntegerField(default=1)  # a new payment request needs a new attempt
    processing_cost_minor = models.BigIntegerField(default=0)
    funding_provider_ref = models.CharField(max_length=100, blank=True)
    funding_link_url = models.URLField(max_length=500, blank=True)
    funding_expires_at = models.DateTimeField(null=True, blank=True)
    funding_charge_id = models.CharField(max_length=100, blank=True)
    payment_started_at = models.DateTimeField(null=True, blank=True)
    payment_failure = models.CharField(max_length=200, blank=True)
    funded_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        constraints = [
            models.CheckConstraint(condition=Q(distributable_minor__gte=0), name="distribution_total_non_negative"),
            models.CheckConstraint(condition=Q(processing_cost_minor__gte=0), name="distribution_cost_non_negative"),
        ]
        indexes = [
            models.Index(fields=["startup", "-created_at"], name="distribution_startup_created"),
            models.Index(fields=["status", "approved_at"], name="distribution_status_approved"),
        ]

    def __str__(self) -> str:
        return f"distribution {self.pk} ({self.status})"

    @property
    def total_due_minor(self) -> int:
        """What the founder pays: the distribution plus the bank processing cost (DIST-A24)."""
        return self.distributable_minor + self.processing_cost_minor

    @property
    def transfer_group(self) -> str:
        return f"distribution_{self.pk}"


class DistributionAllocation(BaseModel):
    """One investor's part of a distribution under one contract."""

    distribution = models.ForeignKey(Distribution, on_delete=models.PROTECT, related_name="allocations")
    contract = models.ForeignKey("contracts.Contract", on_delete=models.PROTECT, related_name="allocations")
    investor = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="allocations")
    share = models.DecimalField(max_digits=28, decimal_places=10)  # percentage of the contract
    ratio_pct = models.DecimalField(max_digits=28, decimal_places=10, null=True, blank=True)
    exact_amount = models.DecimalField(max_digits=28, decimal_places=10)  # before rounding, kept for audit
    amount_minor = models.BigIntegerField()
    status = models.CharField(max_length=10, choices=_choices(c.ALLOCATION_STATUSES), default=c.A_PENDING)
    waiting_reason = models.CharField(max_length=200, blank=True)
    transfer_ref = models.CharField(max_length=100, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    key_version = models.PositiveSmallIntegerField(default=0)  # bumped after a definite provider failure
    last_error = models.CharField(max_length=200, blank=True)
    # Set before the provider call and cleared after a definite refusal: while set, the money may have moved.
    transfer_started_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    settled_at = models.DateTimeField(null=True, blank=True)  # completion handled this row's contract

    class Meta(BaseModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["distribution", "contract"], name="allocation_one_per_contract"),
            models.CheckConstraint(condition=Q(amount_minor__gte=0), name="allocation_amount_non_negative"),
        ]
        indexes = [
            models.Index(fields=["investor", "-created_at"], name="allocation_investor_created"),
            models.Index(fields=["status", "updated_at"], name="allocation_status_updated"),
        ]

    def __str__(self) -> str:
        return f"allocation {self.pk} ({self.status})"

    @property
    def provider_key(self) -> str:
        base = f"dist:{self.distribution_id}:{self.pk}"
        return base + (f"#r{self.key_version}" if self.key_version else "")


class PayoutHold(BaseModel):
    """A payout an Admin must look at first (F04, FR14.1.13). One table for every kind of payout (DIST-A9);
    `target_id` is the allocation, the release, the seller payout or the user, by `scope`."""

    scope = models.CharField(max_length=24, choices=_choices(c.SCOPES))
    target_id = models.UUIDField()
    source = models.CharField(max_length=20, choices=_choices(c.SOURCES))
    reason = models.TextField()
    reason_code = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=10, choices=_choices(c.HOLD_STATUSES), default=c.HOLD_ACTIVE)
    dispute_id = models.UUIDField(null=True, blank=True)
    original_amount_minor = models.BigIntegerField(null=True, blank=True)
    corrected_amount_minor = models.BigIntegerField(null=True, blank=True)
    created_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    decided_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True)

    class Meta(BaseModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "target_id", "source"],
                condition=Q(status=c.HOLD_ACTIVE),
                name="payout_hold_one_active_per_source",
            )
        ]
        indexes = [
            models.Index(fields=["scope", "target_id", "status"], name="payout_hold_target"),
            models.Index(fields=["status", "-created_at"], name="payout_hold_status_created"),
        ]

    def __str__(self) -> str:
        return f"hold {self.source} on {self.scope} {self.target_id} ({self.status})"


class DistributionRefund(BaseModel):
    """Money returned to the founder because an allocation was lowered after they had paid (F05, DIST-A15)."""

    distribution = models.ForeignKey(Distribution, on_delete=models.PROTECT, related_name="refunds")
    allocation = models.ForeignKey(DistributionAllocation, on_delete=models.PROTECT, related_name="refunds")
    hold = models.OneToOneField(PayoutHold, on_delete=models.PROTECT, related_name="refund")
    amount_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=_choices(c.REFUND_STATUSES), default=c.REFUND_PENDING)
    provider_ref = models.CharField(max_length=100, blank=True, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    key_version = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta(BaseModel.Meta):
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="distribution_refund_amount_positive")
        ]

    def __str__(self) -> str:
        return f"distribution refund {self.pk} ({self.status})"

    @property
    def provider_key(self) -> str:
        return f"dist-refund:{self.pk}" + (f"#r{self.key_version}" if self.key_version else "")


class ReconciliationRun(BaseModel):
    """One comparison of the ledger with the payment provider's balances (F07). Never changed after it finished."""

    run_date = models.DateField()
    trigger = models.CharField(max_length=10, choices=_choices(c.TRIGGERS))
    status = models.CharField(max_length=10, choices=_choices(c.RUN_STATUSES))
    mismatches = models.JSONField(default=list)  # [{account, ledger_minor, provider_minor}] or [{account, error}]
    checked = models.PositiveIntegerField(default=0)
    skipped = models.PositiveIntegerField(default=0)
    finished_at = models.DateTimeField()

    class Meta(BaseModel.Meta):
        indexes = [models.Index(fields=["-run_date", "-created_at"], name="reconciliation_date_created")]

    def __str__(self) -> str:
        return f"reconciliation {self.run_date} ({self.status})"
