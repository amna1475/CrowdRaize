"""Reading distributions (DIST-F03). Who sees what is decided in `access`."""

from typing import Any, cast

from drf_spectacular.utils import OpenApiParameter, PolymorphicProxySerializer, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import Role, User
from crowdraise.auth.permissions import IsActiveUser
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import access, challenges, funding
from crowdraise.distributions.api import serializers as s
from crowdraise.distributions.models import Distribution
from crowdraise.platform.errors import DomainError
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle

_VIEW = PolymorphicProxySerializer(
    component_name="DistributionView",
    serializers=[s.DistributionSerializer, s.InvestorDistributionSerializer],
    resource_type_field_name=None,
)
_NOT_FOUND = error_response("Not found.", error_example("not_found", "Not found.", {}, "404"))


def render(user: User, distribution: Distribution) -> dict[str, Any]:
    rows = distribution.allocations.order_by("contract__created_at", "contract_id")
    everything = access.sees_everything(user, distribution)
    visible = list(rows if everything else rows.filter(investor=user))
    distribution.visible_allocations = visible  # type: ignore[attr-defined]
    serializer = s.DistributionSerializer if everything else s.InvestorDistributionSerializer
    return dict(serializer(distribution).data)


class DistributionListView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="distributions_list",
        tags=["distributions"],
        parameters=[
            OpenApiParameter("startup_id", str),
            OpenApiParameter("role", str, enum=["founder", "investor"]),
            OpenApiParameter("cursor", str),
            OpenApiParameter("limit", int),
        ],
        responses={200: _VIEW},
    )
    def get(self, request: Request) -> Response:
        user = cast(User, request.user)
        role = request.query_params.get("role") or ("founder" if user.role == Role.FOUNDER else "investor")
        if role not in ("founder", "investor"):
            raise DomainError(
                "validation_error", "Some fields are invalid.", 400, {"fields": {"role": ["founder or investor."]}}
            )
        rows = access.readable_distributions(user, role)
        if startup_id := request.query_params.get("startup_id"):
            rows = rows.filter(startup_id=access.parse_id(startup_id))
        paginator = CursorPagination()
        page = paginator.paginate_queryset(rows, request, view=self) or []
        return paginator.get_paginated_response([render(user, d) for d in page])


class DistributionDetailView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(operation_id="distributions_detail", tags=["distributions"], responses={200: _VIEW, 404: _NOT_FOUND})
    def get(self, request: Request, distribution_id: str) -> Response:
        user = cast(User, request.user)
        return Response(render(user, access.readable_distribution(user, distribution_id)))


def _conflict(code: str, message: str) -> Any:
    return error_example(code, message, {}, "409")


class ChallengeView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="distribution_allocation_challenge",
        tags=["distributions"],
        request=s.ChallengeSerializer,
        responses={
            200: s.AllocationSerializer,
            404: _NOT_FOUND,
            409: error_response(
                "Not possible now.",
                _conflict("challenge_window_closed", "The time to challenge this payment has passed."),
                _conflict("allocation_not_challengeable", "This payment can no longer be held."),
                _conflict("already_challenged", "You already challenged this payment."),
            ),
        },
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str, allocation_id: str) -> Response:
        body = s.ChallengeSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        row = challenges.challenge(
            cast(User, request.user), distribution_id, allocation_id, body.validated_data["reason"]
        )
        return Response(s.AllocationSerializer(row).data)


_APPROVAL_ERRORS = {
    404: _NOT_FOUND,
    409: error_response(
        "Not possible now.", _conflict("invalid_status_transition", "This distribution can't be changed now.")
    ),
}


class ApproveView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="distribution_approve",
        tags=["distributions"],
        request=None,
        responses={200: s.DistributionSerializer, **_APPROVAL_ERRORS},
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str) -> Response:
        user = cast(User, request.user)
        return Response(render(user, funding.approve(user, distribution_id)))


class FundingLinkView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="distribution_funding_link",
        tags=["distributions"],
        request=None,
        responses={200: s.DistributionSerializer, **_APPROVAL_ERRORS},
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str) -> Response:
        user = cast(User, request.user)
        return Response(render(user, funding.refresh_link(user, distribution_id)))
