from typing import Any

from rest_framework import serializers

from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation, PnLReport, ReconciliationRun


class StrictIntegerField(serializers.IntegerField):
    """A JSON integer only: money never arrives as a float, a string or a boolean."""

    def to_internal_value(self, data: Any) -> int:
        if type(data) is not int:
            self.fail("invalid")
        return super().to_internal_value(data)


def _amount(**kwargs: Any) -> StrictIntegerField:
    return StrictIntegerField(min_value=0, max_value=c.MAX_AMOUNT_MINOR, **kwargs)


class PnLCreateSerializer(serializers.Serializer[Any]):
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    currency = serializers.CharField(max_length=3)
    revenue_minor = _amount()
    expenses_minor = _amount()
    reported_net_minor = StrictIntegerField(
        min_value=-c.MAX_AMOUNT_MINOR, max_value=c.MAX_AMOUNT_MINOR, required=False, allow_null=True
    )
    attachment_id = serializers.UUIDField(required=False, allow_null=True)
    notes = serializers.CharField(max_length=c.NOTES_MAX, required=False, allow_blank=True)


class PnLReportSerializer(serializers.ModelSerializer[PnLReport]):
    startup_id = serializers.UUIDField()
    attachment_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = PnLReport
        fields = (
            "id",
            "startup_id",
            "frequency",
            "period_start",
            "period_end",
            "currency",
            "revenue_minor",
            "expenses_minor",
            "net_profit_minor",
            "reported_net_minor",
            "attachment_id",
            "notes",
            "status",
            "review_reason",
            "reviewed_at",
            "created_at",
        )
        read_only_fields = fields


class PnLDecisionSerializer(serializers.Serializer[Any]):
    decision = serializers.ChoiceField(choices=("accept", "reject"))
    reason = serializers.CharField(max_length=c.REASON_MAX, required=False, allow_blank=True, default="")


class AllocationSerializer(serializers.ModelSerializer[DistributionAllocation]):
    contract_id = serializers.UUIDField()
    investor_id = serializers.UUIDField()
    share_pct = serializers.DecimalField(source="share", max_digits=28, decimal_places=10)
    hold_note = serializers.SerializerMethodField(help_text='"Under review" while the payment is held.')

    def get_hold_note(self, row: DistributionAllocation) -> str:
        return "Under review" if row.status == c.HELD else ""

    class Meta:
        model = DistributionAllocation
        fields = (
            "id",
            "contract_id",
            "investor_id",
            "share_pct",
            "ratio_pct",
            "amount_minor",
            "status",
            "waiting_reason",
            "hold_note",
        )
        read_only_fields = fields


class _DistributionHeader(serializers.ModelSerializer[Distribution]):
    startup_id = serializers.UUIDField()
    period_start = serializers.DateField(source="pnl_report.period_start")
    period_end = serializers.DateField(source="pnl_report.period_end")
    allocations = AllocationSerializer(many=True, source="visible_allocations")

    class Meta:
        model = Distribution
        fields: tuple[str, ...] = (
            "id",
            "startup_id",
            "period_start",
            "period_end",
            "currency",
            "status",
            "created_at",
            "completed_at",
            "allocations",
        )
        read_only_fields = fields


class InvestorDistributionSerializer(_DistributionHeader):
    """An investor's view: the header and only their own allocations."""


class DistributionSerializer(_DistributionHeader):
    """The founder's and Admin's view."""

    pnl_report_id = serializers.UUIDField()

    class Meta(_DistributionHeader.Meta):
        fields = (
            *_DistributionHeader.Meta.fields,
            "pnl_report_id",
            "distributable_minor",
            "workings",
            "funding_link_url",
            "approved_at",
            "processing_cost_minor",
            "funded_at",
        )
        read_only_fields = fields


class ChallengeSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(min_length=20, max_length=c.REASON_MAX)


class ReconciliationRunSerializer(serializers.ModelSerializer[ReconciliationRun]):
    class Meta:
        model = ReconciliationRun
        fields = (
            "id",
            "run_date",
            "status",
            "mismatches",
            "checked",
            "skipped",
            "trigger",
            "created_at",
            "finished_at",
        )
        read_only_fields = fields
