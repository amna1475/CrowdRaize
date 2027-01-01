from typing import cast

from drf_spectacular.utils import extend_schema
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import Role, User
from crowdraise.auth.permissions import ADMIN_BASE_PERMISSIONS, HasAdminPermission, HasRole, IsActiveUser
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import access, services
from crowdraise.distributions import constants as c
from crowdraise.distributions.api import serializers as s
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle

_NOT_FOUND = error_response("Not found.", error_example("not_found", "Not found.", {}, "404"))


class _PnLPagination(CursorPagination):
    ordering = ("-period_start", "-created_at", "-id")


class StartupPnLView(APIView):
    throttle_classes = [GlobalUserThrottle]

    def get_permissions(self) -> list[BasePermission]:
        if self.request.method == "POST":
            return [IsActiveUser(), HasRole(Role.FOUNDER)()]
        return [IsActiveUser()]

    @extend_schema(
        operation_id="pnl_list",
        tags=["distributions"],
        responses={200: s.PnLReportSerializer(many=True), 404: _NOT_FOUND},
    )
    def get(self, request: Request, startup_id: str) -> Response:
        reports = access.readable_reports(cast(User, request.user), access.parse_id(startup_id))
        paginator = _PnLPagination()
        page = paginator.paginate_queryset(reports, request, view=self)
        return paginator.get_paginated_response(s.PnLReportSerializer(page, many=True).data)

    @extend_schema(
        operation_id="pnl_create",
        tags=["distributions"],
        request=s.PnLCreateSerializer,
        responses={
            201: s.PnLReportSerializer,
            400: error_response(
                "Invalid report.",
                error_example(
                    "validation_error",
                    "Some fields are invalid.",
                    {"fields": {"period_end": ["This period has not ended yet."]}},
                    "400",
                ),
            ),
            404: _NOT_FOUND,
            409: error_response(
                "Not possible now.",
                error_example("pnl_period_exists", "A report for this period already exists.", {}, "409"),
                error_example(
                    "no_distribution_contract", "No active contract needs a report for this period.", {}, "409"
                ),
            ),
        },
    )
    @idempotent()
    def post(self, request: Request, startup_id: str) -> Response:
        body = s.PnLCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        report = services.submit(cast(User, request.user), startup_id, body.validated_data)
        return Response(s.PnLReportSerializer(report).data, status=201)


class PnLDetailView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="pnl_detail", tags=["distributions"], responses={200: s.PnLReportSerializer, 404: _NOT_FOUND}
    )
    def get(self, request: Request, report_id: str) -> Response:
        report = access.readable_report(cast(User, request.user), report_id)
        return Response(s.PnLReportSerializer(report).data)


class AdminPnLDecisionView(APIView):
    permission_classes = [*ADMIN_BASE_PERMISSIONS, HasAdminPermission(c.ADMIN_AREA)]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="admin_pnl_decision",
        tags=["distributions"],
        request=s.PnLDecisionSerializer,
        responses={
            200: s.PnLReportSerializer,
            404: _NOT_FOUND,
            409: error_response(
                "Already decided.",
                error_example("invalid_status_transition", "This report was already decided.", {}, "409"),
            ),
        },
    )
    def post(self, request: Request, report_id: str) -> Response:
        body = s.PnLDecisionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        report = services.decide(report_id, actor=cast(User, request.user), **body.validated_data)
        return Response(s.PnLReportSerializer(report).data)
