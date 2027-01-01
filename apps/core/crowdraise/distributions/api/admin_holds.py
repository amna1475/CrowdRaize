"""`/admin/payout-holds` (ADMN-F11 routes, FR14.1.13)."""

from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import User
from crowdraise.auth.permissions import ADMIN_BASE_PERMISSIONS, HasAdminPermission
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import admin_holds, payout_holds
from crowdraise.distributions import constants as c
from crowdraise.distributions.api import serializers as s
from crowdraise.platform.errors import DomainError
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle

PAYOUTS_AREA = "payouts"
_FILTERS = {"status": c.HOLD_STATUSES, "source": c.HOLD_SOURCES, "scope": c.HOLD_SCOPES}


class PayoutHoldSerializer(serializers.Serializer[dict[str, Any]]):
    """One hold. The amount, currency, affected user and report fields are null where the scope has none."""

    id = serializers.UUIDField()
    scope = serializers.ChoiceField(choices=c.HOLD_SCOPES)
    target_id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=c.HOLD_SOURCES)  # type: ignore[assignment]  # shadows Field.source
    reason = serializers.CharField()
    reason_code = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=c.HOLD_STATUSES)
    amount_minor = serializers.IntegerField(allow_null=True, help_text="The amount payable now.")
    original_amount_minor = serializers.IntegerField(allow_null=True)
    corrected_amount_minor = serializers.IntegerField(allow_null=True)
    currency = serializers.CharField(allow_null=True)
    affected_user_id = serializers.UUIDField(allow_null=True)
    distribution_id = serializers.UUIDField(allow_null=True)
    pnl_report_id = serializers.UUIDField(allow_null=True)
    flags = serializers.ListField(child=serializers.DictField(), help_text="The P&L report's consistency flags.")
    dispute_id = serializers.UUIDField(allow_null=True)
    created_at = serializers.DateTimeField()
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_reason = serializers.CharField(allow_blank=True)


class HoldDecisionSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(min_length=c.REASON_MIN, max_length=c.REASON_MAX)


class HoldCorrectionSerializer(HoldDecisionSerializer):
    amount_minor = s.StrictIntegerField(min_value=0, max_value=c.MAX_AMOUNT_MINOR, help_text="0 cancels the payment.")


class _Pagination(CursorPagination):
    ordering = ("created_at", "id")  # a queue: the oldest first


_FORBIDDEN = error_response(
    "Not an Admin with the payouts permission.", error_example("forbidden_role", "Not allowed.", {}, "403")
)
_NOT_FOUND = error_response("Not found.", error_example("not_found", "Not found.", {}, "404"))


def _refusals(*codes: str) -> Any:
    examples = (error_example(code, "Not possible now.", {}, "409") for code in codes)
    return error_response("Not possible now.", *examples)


class _PayoutsAdminView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(PAYOUTS_AREA))
    throttle_classes = (GlobalUserThrottle,)


def _one(hold: Any) -> Response:
    return Response(PayoutHoldSerializer(admin_holds.rows([hold])[0]).data)


class AdminPayoutHoldListView(_PayoutsAdminView):
    @extend_schema(
        operation_id="admin_payout_holds_list",
        tags=["distributions"],
        summary="Payout holds (Admin)",
        description="Held payments, oldest first. Admins with the payouts permission (and 2FA).",
        parameters=[
            *[OpenApiParameter(name, str, enum=list(values)) for name, values in _FILTERS.items()],
            OpenApiParameter("cursor", str, description="`next_cursor` from the previous page."),
            OpenApiParameter("limit", int),
        ],
        responses={200: PayoutHoldSerializer(many=True), 403: _FORBIDDEN},
    )
    def get(self, request: Request) -> Response:
        filters: dict[str, str] = {}
        for name, values in _FILTERS.items():
            value = request.query_params.get(name)
            if not value:
                continue
            if value not in values:
                raise DomainError(
                    "validation_error", "Some fields are invalid.", 400, {"fields": {name: ["Unknown value."]}}
                )
            filters[name] = value
        paginator = _Pagination()
        page = list(paginator.paginate_queryset(payout_holds.list_holds(**filters), request, view=self) or [])
        rows: Any = admin_holds.rows(page)
        return paginator.get_paginated_response(PayoutHoldSerializer(rows, many=True).data)


class AdminPayoutHoldApproveView(_PayoutsAdminView):
    @extend_schema(
        operation_id="admin_payout_holds_approve",
        tags=["distributions"],
        summary="Release a payout hold (Admin)",
        description="The payment goes out in the next run unless another hold on it is still active.",
        request=HoldDecisionSerializer,
        responses={
            200: PayoutHoldSerializer,
            403: _FORBIDDEN,
            404: _NOT_FOUND,
            409: _refusals("hold_not_active", "dispute_open", "user_suspended"),
        },
    )
    @idempotent()
    def post(self, request: Request, hold_id: str) -> Response:
        hold = admin_holds.get(hold_id)
        body = HoldDecisionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _one(admin_holds.release(hold, actor=cast(User, request.user), **body.validated_data))


class AdminPayoutHoldCorrectView(_PayoutsAdminView):
    @extend_schema(
        operation_id="admin_payout_holds_correct",
        tags=["distributions"],
        summary="Correct a held payment (Admin)",
        description=(
            "Sets the final amount of a held distribution payment and closes all its holds. A correction whose old or "
            "new amount is above `dual_approval_amount_minor` is refused until second approval exists."
        ),
        request=HoldCorrectionSerializer,
        responses={
            200: PayoutHoldSerializer,
            403: _FORBIDDEN,
            404: _NOT_FOUND,
            409: _refusals(
                "hold_not_active",
                "dispute_open",
                "user_suspended",
                "second_approval_required",
                "correction_not_supported",
                "correction_exceeds_funded",
                "payment_processing",
            ),
        },
    )
    @idempotent()
    def post(self, request: Request, hold_id: str) -> Response:
        hold = admin_holds.get(hold_id)
        body = HoldCorrectionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _one(admin_holds.correct(hold, actor=cast(User, request.user), **body.validated_data))
