from typing import Any

from django.db import models
from django.db.models import F, Q

from crowdraise.milestones import constants as c
from crowdraise.platform.models import BaseModel


class Milestone(BaseModel):
    """One deliverable of a contract's milestone schedule (MILE-F01, spec §7 Milestone).

    `seq`, `title`, `description` and `release_amount_minor` come from the signed `terms_snapshot` and never change;
    only a dispute extension (MILE-F10) moves `due_at`. DASH reads these field names (`dashboards/readers.py`).
    """

    contract = models.ForeignKey("contracts.Contract", on_delete=models.PROTECT, related_name="milestones")
    seq = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=c.TITLE_MAX)
    description = models.CharField(max_length=c.DESCRIPTION_MAX, blank=True)
    release_amount_minor = models.BigIntegerField()
    released_amount_minor = models.BigIntegerField(default=0)
    refunded_amount_minor = models.BigIntegerField(default=0)  # MILE-F10: refunded by a dispute outcome
    currency = models.CharField(max_length=3)
    due_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=[(s, s) for s in c.STATUSES], default=c.PENDING)
    evidence = models.JSONField(default=dict, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    review_deadline_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.TextField(blank=True)
    escalated_at = models.DateTimeField(null=True, blank=True)  # MILE-F03: when the review went to an Admin
    due_reminded_at = models.DateTimeField(null=True, blank=True)
    overdue_flagged_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ("contract", "seq")
        constraints = [
            models.UniqueConstraint(fields=["contract", "seq"], name="milestone_contract_seq_unique"),
            models.CheckConstraint(condition=Q(seq__gte=1) & Q(seq__lte=c.MAX_SEQ), name="milestone_seq_range"),
            models.CheckConstraint(condition=Q(release_amount_minor__gt=0), name="milestone_release_amount_positive"),
            models.CheckConstraint(
                condition=Q(released_amount_minor__gte=0) & Q(released_amount_minor__lte=F("release_amount_minor")),
                name="milestone_released_within_amount",
            ),
            models.CheckConstraint(
                condition=Q(refunded_amount_minor__gte=0)
                & Q(refunded_amount_minor__lte=F("release_amount_minor") - F("released_amount_minor")),
                name="milestone_refunded_within_rest",
            ),
            models.CheckConstraint(condition=Q(status__in=c.STATUSES), name="milestone_status_valid"),
        ]
        indexes = [
            models.Index(fields=["status", "due_at"], name="milestone_status_due_idx"),
            models.Index(fields=["status", "review_deadline_at"], name="milestone_status_review_idx"),
        ]

    def __str__(self) -> str:
        return f"Milestone({self.contract_id} #{self.seq}, {self.status})"

    @property
    def unreleased_minor(self) -> int:
        """What is still attached to the milestone: neither released nor refunded (MILE-F10)."""
        return self.release_amount_minor - self.released_amount_minor - self.refunded_amount_minor

    def settle_status(self) -> None:
        """Status after money moved: nothing left → `released` (or `refunded` once any part was refunded); a rest
        left after a release or refund → `partially_released`; otherwise unchanged."""
        if self.unreleased_minor <= 0:
            self.status = c.RELEASED if self.refunded_amount_minor == 0 else c.REFUNDED
        elif self.released_amount_minor or self.refunded_amount_minor:
            self.status = c.PARTIALLY_RELEASED


class PayoutAccount(BaseModel):
    """A user's payout account at the payment provider (MILE-F04, spec §8 M8.3).

    The provider verifies the bank account; CrowdRaise keeps only its last four digits and the provider's reference
    (`external_account_ref`, never shown to users). One row per user: DIST and MKT pay into the same account later.
    """

    user = models.OneToOneField("accounts.User", on_delete=models.PROTECT, related_name="payout_account")
    provider = models.CharField(max_length=10, choices=[(p, p) for p in c.PAYOUT_PROVIDERS])
    provider_account_id = models.CharField(max_length=100, unique=True)
    status = models.CharField(
        max_length=12, choices=[(s, s) for s in c.PAYOUT_ACCOUNT_STATUSES], default=c.PAYOUT_PENDING
    )
    currency = models.CharField(max_length=3, default="USD")
    bank_last4 = models.CharField(max_length=4, blank=True)
    external_account_ref = models.CharField(max_length=100, blank=True)
    onboarded_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_link_at = models.DateTimeField(null=True, blank=True)  # MILE-F11: the founder last opened onboarding

    class Meta(BaseModel.Meta):
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"payout account {self.provider_account_id} ({self.status})"


class Release(BaseModel):
    """Money released to the founder for a milestone (MILE-F05). One normal release per milestone; F10's
    dispute-bound releases carry `dispute_id`. Posting is atomic with a consumed CNTR release authorization."""

    contract = models.ForeignKey("contracts.Contract", on_delete=models.PROTECT, related_name="releases")
    milestone = models.ForeignKey(Milestone, on_delete=models.PROTECT, related_name="releases")
    dispute_id = models.UUIDField(null=True, blank=True)
    gross_minor = models.BigIntegerField()
    fee_minor = models.BigIntegerField()
    net_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    authorization_id = models.UUIDField(null=True, blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    status = models.CharField(max_length=12, choices=[(s, s) for s in c.RELEASE_STATUSES], default=c.RELEASE_PENDING)
    waiting_reason = models.CharField(max_length=200, blank=True)
    transfer_ref = models.CharField(max_length=100, blank=True)
    fee_move_ref = models.CharField(max_length=100, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)
    key_version = models.PositiveSmallIntegerField(default=0)  # bumped after a definite provider failure

    class Meta(BaseModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["milestone"], condition=Q(dispute_id__isnull=True), name="release_one_normal_per_milestone"
            ),
            models.UniqueConstraint(fields=["milestone", "dispute_id"], name="release_milestone_dispute_unique"),
            models.CheckConstraint(
                condition=Q(gross_minor=F("fee_minor") + F("net_minor")), name="release_gross_is_fee_plus_net"
            ),
            models.CheckConstraint(
                condition=Q(gross_minor__gt=0) & Q(fee_minor__gte=0) & Q(net_minor__gte=0),
                name="release_amounts_valid",
            ),
        ]
        indexes = [models.Index(fields=["status", "updated_at"], name="release_status_updated")]

    def __str__(self) -> str:
        return f"release {self.pk} ({self.status})"

    def provider_key(self, prefix: str) -> str:
        return f"{prefix}:{self.pk}" + (f"#r{self.key_version}" if self.key_version else "")


class Payout(BaseModel):
    """Money paid from a connected account to its owner's bank (MILE-F05, module rule 4): a founder's release, or a
    distribution to an investor (DIST-F06)."""

    recipient = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="payouts")
    release = models.OneToOneField(Release, on_delete=models.PROTECT, null=True, blank=True, related_name="payout")
    source = models.CharField(max_length=16, choices=[(s, s) for s in c.PAYOUT_SOURCES], default=c.SOURCE_RELEASE)
    source_id = models.UUIDField(null=True, blank=True)  # the allocation or earning of another module (DIST-F06)
    amount_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3)
    provider_ref = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=12, choices=[(s, s) for s in c.PAYOUT_STATUSES], default=c.PAYOUT_PENDING)
    waiting_reason = models.CharField(max_length=200, blank=True)
    idempotency_key = models.CharField(max_length=120, unique=True)  # `payout:<release id>`
    attempts = models.PositiveSmallIntegerField(default=0)  # failed tries since the last accepted send
    key_version = models.PositiveSmallIntegerField(default=0)  # bumped after a definite provider failure
    last_error = models.CharField(max_length=200, blank=True)
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="payout_amount_positive"),
            models.UniqueConstraint(
                fields=["source", "source_id"], condition=Q(source_id__isnull=False), name="payout_one_per_source"
            ),
        ]
        indexes = [
            models.Index(fields=["recipient", "-created_at"], name="payout_recipient_created"),
            models.Index(fields=["status", "updated_at"], name="payout_status_updated"),
            models.Index(fields=["provider_ref"], name="payout_provider_ref"),
        ]

    def __str__(self) -> str:
        return f"payout {self.pk} ({self.status})"

    @property
    def provider_key(self) -> str:
        return self.idempotency_key + (f"#r{self.key_version}" if self.key_version else "")


class StatementSnapshot(BaseModel):
    """The contract's final statement, frozen at completion (MILE-F07, §8 M7.8). Written once with `data={}`; F08
    back-fills an empty `data` exactly once. Any other change is refused."""

    contract = models.OneToOneField("contracts.Contract", on_delete=models.PROTECT, related_name="statement_snapshot")
    data = models.JSONField(default=dict, blank=True)
    generated_at = models.DateTimeField()

    class Meta(BaseModel.Meta):
        ordering = ("-generated_at",)

    def __str__(self) -> str:
        return f"statement snapshot {self.contract_id}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            stored = StatementSnapshot.objects.filter(pk=self.pk).values_list("data", flat=True).first()
            if stored:
                raise ValueError("A statement snapshot cannot change once its data is filled.")
        super().save(*args, **kwargs)


class MilestoneExtension(BaseModel):
    """A new due date given by a dispute decision (MILE-F10, outcome `extension`)."""

    milestone = models.ForeignKey(Milestone, on_delete=models.PROTECT, related_name="extensions")
    old_due_at = models.DateTimeField()
    new_due_at = models.DateTimeField()
    dispute_id = models.UUIDField()
    created_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta(BaseModel.Meta):
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"extension {self.milestone_id} → {self.new_due_at:%Y-%m-%d}"


class OutcomeApplication(BaseModel):
    """A dispute outcome carried out by MILE (MILE-F10). Written last, once every step succeeded; one per dispute."""

    dispute_id = models.UUIDField(unique=True)
    milestone = models.ForeignKey(Milestone, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    release = models.ForeignKey(Release, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    outcome = models.CharField(max_length=20, choices=[(o, o) for o in c.OUTCOMES])
    result = models.JSONField(default=dict, blank=True)
    applied_by = models.ForeignKey("accounts.User", on_delete=models.PROTECT, null=True, blank=True, related_name="+")

    class Meta(BaseModel.Meta):
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"outcome {self.outcome} for dispute {self.dispute_id}"


class PayoutAccountChange(BaseModel):
    """A founder's payout bank account changed at the provider (MILE-F11, §7 PayoutAccountChange, module rule 11).
    Provider references only, never bank numbers. Releases and payouts to the founder wait until
    `release_hold_until`; `released_notified_at` marks the founder's one `payout.released` notice."""

    user = models.ForeignKey("accounts.User", on_delete=models.PROTECT, related_name="payout_account_changes")
    payout_account = models.ForeignKey(PayoutAccount, on_delete=models.PROTECT, related_name="changes")
    old_account_ref = models.CharField(max_length=100, blank=True)
    new_account_ref = models.CharField(max_length=100)
    changed_at = models.DateTimeField()
    release_hold_until = models.DateTimeField()
    notified_investors = models.JSONField(default=list, blank=True)
    source = models.CharField(max_length=20, choices=[(s, s) for s in c.CHANGE_SOURCES])
    released_notified_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        ordering = ("-changed_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["payout_account", "new_account_ref"], name="payout_account_change_once_per_ref"
            )
        ]
        indexes = [models.Index(fields=["user", "release_hold_until"], name="payout_change_user_hold")]

    def __str__(self) -> str:
        return f"payout account change {self.pk} (hold until {self.release_hold_until:%Y-%m-%d %H:%M})"
