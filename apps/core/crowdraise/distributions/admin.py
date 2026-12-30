from django.contrib import admin

from crowdraise.distributions.models import (
    Distribution,
    DistributionAllocation,
    DistributionRefund,
    LossCarryForward,
    PayoutHold,
    PnLReport,
    ReconciliationRun,
)


class ReadOnlyAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Read-only: these rows change only through the DIST services."""

    def has_add_permission(self, request: object) -> bool:
        return False

    def has_change_permission(self, request: object, obj: object = None) -> bool:
        return False

    def has_delete_permission(self, request: object, obj: object = None) -> bool:
        return False


@admin.register(PnLReport)
class PnLReportAdmin(ReadOnlyAdmin):
    list_display = ("startup", "frequency", "period_start", "period_end", "status", "created_at")
    list_filter = ("status", "frequency")


@admin.register(Distribution)
class DistributionAdmin(ReadOnlyAdmin):
    list_display = ("id", "startup", "status", "distributable_minor", "currency", "approved_at", "completed_at")
    list_filter = ("status",)


@admin.register(DistributionAllocation)
class DistributionAllocationAdmin(ReadOnlyAdmin):
    list_display = ("id", "distribution", "investor", "amount_minor", "status", "waiting_reason", "sent_at")
    list_filter = ("status",)


@admin.register(PayoutHold)
class PayoutHoldAdmin(ReadOnlyAdmin):
    list_display = ("id", "scope", "target_id", "source", "status", "created_at", "decided_at")
    list_filter = ("status", "scope", "source")


@admin.register(DistributionRefund)
class DistributionRefundAdmin(ReadOnlyAdmin):
    list_display = ("id", "distribution", "amount_minor", "status", "attempts", "last_error")
    list_filter = ("status",)


@admin.register(LossCarryForward)
class LossCarryForwardAdmin(ReadOnlyAdmin):
    list_display = ("startup", "frequency", "currency", "balance_minor", "updated_at")


@admin.register(ReconciliationRun)
class ReconciliationRunAdmin(ReadOnlyAdmin):
    list_display = ("run_date", "trigger", "status", "checked", "skipped", "finished_at")
    list_filter = ("status",)
