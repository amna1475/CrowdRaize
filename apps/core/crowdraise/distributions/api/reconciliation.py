"""`GET /admin/reconciliation` (DIST-F07)."""

from datetime import date

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.auth.permissions import ADMIN_BASE_PERMISSIONS, HasAdminPermission
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import constants as c
from crowdraise.distributions.api import serializers as s
from crowdraise.distributions.models import ReconciliationRun
from crowdraise.platform.errors import DomainError
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle


class AdminReconciliationView(APIView):
    permission_classes = [*ADMIN_BASE_PERMISSIONS, HasAdminPermission(c.MONITORING_AREA)]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="admin_reconciliation_list",
        tags=["distributions"],
        summary="Reconciliation runs (Admin)",
        description=(
            "The daily comparisons of the ledger with the payment provider, newest first, optionally for one `date`. "
            "Admins with the monitoring permission (and 2FA)."
        ),
        parameters=[
            OpenApiParameter("date", str, description="Only runs of this date (YYYY-MM-DD)."),
            OpenApiParameter("cursor", str, description="`next_cursor` from the previous page."),
        ],
        responses={
            200: s.ReconciliationRunSerializer(many=True),
            400: error_response(
                "Bad date.",
                error_example(
                    "validation_error", "Some fields are invalid.", {"fields": {"date": ["Bad date."]}}, "400"
                ),
            ),
            403: error_response(
                "Not an Admin with this permission.", error_example("forbidden_role", "Not allowed.", {}, "403")
            ),
        },
    )
    def get(self, request: Request) -> Response:
        queryset = ReconciliationRun.objects.all()
        wanted = request.query_params.get("date")
        if wanted:
            try:
                queryset = queryset.filter(run_date=date.fromisoformat(wanted))
            except ValueError as exc:
                raise DomainError(
                    "validation_error", "Some fields are invalid.", 400, {"fields": {"date": ["Use YYYY-MM-DD."]}}
                ) from exc
        paginator = CursorPagination()
        page = list(paginator.paginate_queryset(queryset, request, view=self) or [])
        return paginator.get_paginated_response(s.ReconciliationRunSerializer(page, many=True).data)
