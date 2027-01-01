"""`/admin/monitoring/money-retries` (ADMN-F14 routes, REL-7): see failed money movements and confirm one more
attempt."""

from typing import Any, cast
from uuid import UUID

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import User
from crowdraise.auth.permissions import ADMIN_BASE_PERMISSIONS, HasAdminPermission
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.funding import constants as c
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest
from crowdraise.platform.errors import DomainError
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle

MONITORING_AREA = "monitoring"

_LABELS = {
    "treasury_move": "Moving a funding payment into the held balance",
    "refund": "Refund to an investor",
    "release_transfer": "Milestone release to the founder",
    "release_fee_move": "Platform fee on a milestone release",
    "payout": "Bank payout",
    "dispute": "Refund decided in a dispute",
    "distribution_allocation": "Distribution payment to an investor",
    "distribution_refund": "Distribution refund to the founder",
}


class MoneyRetrySerializer(serializers.Serializer[dict[str, Any]]):
    id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=c.RETRY_KINDS)
    ref_type = serializers.CharField()
    ref_id = serializers.UUIDField()
    contract_id = serializers.UUIDField(allow_null=True)
    label = serializers.CharField()  # type: ignore[assignment]  # shadows Field.label
    amount_minor = serializers.IntegerField(allow_null=True, help_text="Type this figure to confirm.")
    currency = serializers.CharField(allow_null=True)
    last_error = serializers.CharField(help_text="Why the last attempt failed (a code).")
    auto_retried = serializers.BooleanField()
    status = serializers.ChoiceField(choices=c.RETRY_STATUSES)
    created_at = serializers.DateTimeField()
    confirmed_by = serializers.UUIDField(allow_null=True)
    confirmed_at = serializers.DateTimeField(allow_null=True)
    confirm_reason = serializers.CharField(allow_blank=True)


class MoneyRetryResultSerializer(MoneyRetrySerializer):
    succeeded = serializers.BooleanField(help_text="False: the attempt failed and a new request is waiting.")
    follow_up_id = serializers.UUIDField(allow_null=True)


class ConfirmSerializer(serializers.Serializer[Any]):
    reason = serializers.CharField(min_length=c.REASON_MIN, max_length=c.REASON_MAX)
    amount_minor = serializers.IntegerField(min_value=0)

    def validate_amount_minor(self, value: int) -> int:
        if type(self.initial_data.get("amount_minor")) is not int:
            raise serializers.ValidationError("A valid integer is required.")
        return value


_COLUMNS = (
    "id",
    "kind",
    "ref_type",
    "ref_id",
    "contract_id",
    "auto_retried",
    "status",
    "created_at",
    "confirmed_by",
    "confirmed_at",
    "confirm_reason",
)


def _row(request: MoneyRetryRequest) -> dict[str, Any]:
    money = retries.amount_of(request)
    row: dict[str, Any] = {name: getattr(request, name) for name in _COLUMNS}
    row.update(
        last_error=request.error,
        label=_LABELS.get(request.ref_type, request.ref_type),
        amount_minor=money[0] if money else None,
        currency=money[1] if money else None,
    )
    return row


class _Pagination(CursorPagination):
    ordering = ("created_at", "id")  # a queue: the oldest first


_FORBIDDEN = error_response(
    "Not an Admin with the monitoring permission.", error_example("forbidden_role", "Not allowed.", {}, "403")
)


class _MonitoringAdminView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(MONITORING_AREA))
    throttle_classes = (GlobalUserThrottle,)


class AdminMoneyRetryListView(_MonitoringAdminView):
    @extend_schema(
        operation_id="admin_money_retries_list",
        tags=["funding"],
        summary="Failed money movements (Admin)",
        description=(
            "Requests in one `status` (default: waiting for confirmation), oldest first. Admins with the monitoring "
            "permission (and 2FA)."
        ),
        parameters=[
            OpenApiParameter("status", str, enum=list(c.RETRY_STATUSES)),
            OpenApiParameter("cursor", str, description="`next_cursor` from the previous page."),
            OpenApiParameter("limit", int),
        ],
        responses={200: MoneyRetrySerializer(many=True), 403: _FORBIDDEN},
    )
    def get(self, request: Request) -> Response:
        status = request.query_params.get("status") or c.RETRY_AWAITING
        if status not in c.RETRY_STATUSES:
            raise DomainError(
                "validation_error", "Some fields are invalid.", 400, {"fields": {"status": ["Unknown status."]}}
            )
        paginator = _Pagination()
        queryset = MoneyRetryRequest.objects.filter(status=status)
        page = list(paginator.paginate_queryset(queryset, request, view=self) or [])
        rows: Any = [_row(r) for r in page]
        return paginator.get_paginated_response(MoneyRetrySerializer(rows, many=True).data)


class AdminMoneyRetryConfirmView(_MonitoringAdminView):
    @extend_schema(
        operation_id="admin_money_retries_confirm",
        tags=["funding"],
        summary="Confirm one more attempt (Admin)",
        description="Makes exactly one attempt. `amount_minor` must equal the request's amount.",
        request=ConfirmSerializer,
        responses={
            200: MoneyRetryResultSerializer,
            403: _FORBIDDEN,
            404: error_response("Not found.", error_example("not_found", "Not found.", {}, "404")),
            409: error_response(
                "Not possible now.",
                error_example("amount_mismatch", "The amount does not match.", {}, "409"),
                error_example("retry_not_open", "This retry request was already handled.", {}, "409"),
                error_example("retry_not_supported", "This money movement cannot be retried yet.", {}, "409"),
            ),
        },
    )
    @idempotent()
    def post(self, request: Request, request_id: str) -> Response:
        try:
            found = MoneyRetryRequest.objects.filter(pk=UUID(request_id)).first()
        except ValueError:
            found = None
        if found is None:
            raise DomainError("not_found", "Not found.", 404)
        body = ConfirmSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        if found.status == c.RETRY_AWAITING:
            money = retries.amount_of(found)
            if money is None:
                raise DomainError("retry_not_supported", "This money movement cannot be retried yet.", 409)
            if money[0] != body.validated_data["amount_minor"]:
                raise DomainError("amount_mismatch", "The amount does not match.", 409)
        # Not in a transaction: `confirm` calls the provider outside its own lock.
        done = retries.confirm(found, actor=cast(User, request.user), reason=body.validated_data["reason"])
        follow_up = retries.open_request(done.kind, done.ref_id)
        result = {**_row(done), "succeeded": follow_up is None, "follow_up_id": follow_up.pk if follow_up else None}
        return Response(MoneyRetryResultSerializer(result).data)
