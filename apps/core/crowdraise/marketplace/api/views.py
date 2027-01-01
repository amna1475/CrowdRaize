from typing import Any, cast

from django.db.models import QuerySet
from drf_spectacular.utils import OpenApiExample, OpenApiParameter
from rest_framework.generics import ListAPIView
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import Role, User
from crowdraise.auth.permissions import (
    ADMIN_BASE_PERMISSIONS,
    FORBIDDEN_ROLE_MESSAGE,
    HasAdminPermission,
    HasRole,
    IsActiveUser,
)
from crowdraise.auth.serializers import error_example
from crowdraise.marketplace import review, services
from crowdraise.marketplace.api import serializers as s
from crowdraise.marketplace.models import AgentListing, ListingStatus
from crowdraise.onboarding.api.docs import schema
from crowdraise.platform.errors import DomainError
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination

ENGINEER = HasRole(Role.ENGINEER)

FORBIDDEN = error_example("forbidden_role", FORBIDDEN_ROLE_MESSAGE, {}, "403")
NOT_FOUND = error_example("not_found", "Not found.", {}, "404")
INVALID = error_example(
    "validation_error",
    "Invalid input.",
    {"fields": {"inputs_schema": ["properties.address.type: must be one of: string, number, integer, boolean."]}},
    "400",
)
INCOMPLETE = error_example(
    "validation_error",
    "Invalid input.",
    {"fields": {"outputs_schema": ["Add this before you submit the listing."]}},
    "400",
)
FILE_NOT_READY = error_example("file_not_ready", "The file is not ready yet.", {"scan_status": "pending"}, "409")
LOCKED = error_example("listing_locked", "This listing can't be edited right now.", {"status": "pending_review"}, "409")
VERSION_CONFLICT = error_example(
    "version_conflict",
    "This record was changed by someone else. Reload and try again.",
    {"current_version": 4},
    "409",
)
NOT_DRAFT = error_example(
    "listing_not_draft", "Only a draft that was never published can be deleted.", {"status": "published"}, "409"
)
CANNOT_SUBMIT = error_example(
    "invalid_status_transition",
    "This listing can't be submitted right now.",
    {"from": "suspended", "to": "pending_review"},
    "409",
)
CANNOT_UNPUBLISH = error_example(
    "invalid_status_transition",
    "Only a published listing can be unpublished.",
    {"from": "draft", "to": "unpublished"},
    "409",
)
_FIELD = {"type": "string", "title": "Topic", "maxLength": 200}
CREATE_REQUEST = OpenApiExample(
    "hosted_listing",
    value={
        "title": "Launch post writer",
        "category": "social_media",
        "delivery": "hosted",
        "description": "Writes three launch posts from one topic.",
        "inputs_schema": {"type": "object", "properties": {"topic": _FIELD}, "required": ["topic"]},
        "outputs_schema": {"type": "object", "properties": {"post": {"type": "string"}}, "required": ["post"]},
        "sample_results": [{"text": "Today we are opening the doors."}],
        "price_minor": 4900,
        "per_run_fee_minor": 100,
        "hosted": {
            "system_prompt": "You write short, factual launch posts for startups.",
            "tools": ["social_post_draft"],
            "model": "standard",
            "max_tokens_per_run": 2000,
        },
    },
    request_only=True,
)


class _SellerView(APIView):
    def get_permissions(self) -> list[BasePermission]:
        return [IsActiveUser(), ENGINEER()]


def _detail(listing: AgentListing, status: int = 200) -> Response:
    return Response(s.SellerListingSerializer(listing).data, status=status)


class SellerListingsView(_SellerView, ListAPIView[AgentListing]):
    serializer_class = s.SellerListingCardSerializer
    pagination_class = CursorPagination

    def get_queryset(self) -> QuerySet[AgentListing]:
        return services.seller_listings(cast("User", self.request.user))

    @schema(
        operation_id="marketplace_seller_listing_list",
        responses={200: s.SellerListingCardSerializer(many=True)},
        examples=[FORBIDDEN],
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @schema(
        operation_id="marketplace_seller_listing_create",
        request=s.ListingInputSerializer,
        responses={201: s.SellerListingSerializer},
        examples=[CREATE_REQUEST, INVALID, FORBIDDEN, FILE_NOT_READY],
        description="Create a draft. Only `title`, `category` and `delivery` are needed until it is submitted.",
    )
    @idempotent(required=False)
    def post(self, request: Request) -> Response:
        body = s.ListingInputSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        return _detail(services.create_listing(cast("User", request.user), dict(body.validated_data)), 201)


class SellerListingView(_SellerView):
    @schema(
        operation_id="marketplace_seller_listing_retrieve",
        responses={200: s.SellerListingSerializer},
        examples=[FORBIDDEN, NOT_FOUND],
    )
    def get(self, request: Request, listing_id: str) -> Response:
        return _detail(services.get_owned(cast("User", request.user), listing_id))

    @schema(
        operation_id="marketplace_seller_listing_update",
        request=s.ListingPatchSerializer,
        responses={200: s.SellerListingSerializer},
        examples=[INVALID, FORBIDDEN, NOT_FOUND, LOCKED, VERSION_CONFLICT, FILE_NOT_READY],
        description="Change the working copy. A published version stays on sale unchanged until the edit is submitted "
        "and approved. Changing `delivery` drops the hosted settings or the package of the old type.",
    )
    def patch(self, request: Request, listing_id: str) -> Response:
        user = cast("User", request.user)
        services.get_owned(user, listing_id)  # 404 before any validation message
        body = s.ListingPatchSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = dict(body.validated_data)
        version = data.pop("version")
        return _detail(services.update_listing(user, listing_id, data, version=version))

    @schema(
        operation_id="marketplace_seller_listing_delete",
        responses={204: None},
        examples=[FORBIDDEN, NOT_FOUND, NOT_DRAFT],
    )
    def delete(self, request: Request, listing_id: str) -> Response:
        services.delete_listing(cast("User", request.user), listing_id)
        return Response(status=204)


class SellerListingSubmitView(_SellerView):
    @schema(
        operation_id="marketplace_seller_listing_submit",
        request=None,
        responses={200: s.SellerListingSerializer},
        examples=[INCOMPLETE, FORBIDDEN, NOT_FOUND, CANNOT_SUBMIT],
    )
    def post(self, request: Request, listing_id: str) -> Response:
        return _detail(services.submit_listing(cast("User", request.user), listing_id))


class SellerListingUnpublishView(_SellerView):
    @schema(
        operation_id="marketplace_seller_listing_unpublish",
        request=None,
        responses={200: s.SellerListingSerializer},
        examples=[FORBIDDEN, NOT_FOUND, CANNOT_UNPUBLISH],
    )
    def post(self, request: Request, listing_id: str) -> Response:
        return _detail(services.unpublish_listing(cast("User", request.user), listing_id))


# --- MKT-F02: Admin review ----------------------------------------------------------------------------------------

REVIEWER = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(review.AREA))
NO_PERMISSION = error_example("forbidden_role", "You don't have the marketplace permission.", {}, "403")
BAD_STATUS = error_example("validation_error", "Invalid input.", {"fields": {"status": ["Unknown status."]}}, "400")
BAD_REASON = error_example(
    "validation_error", "Invalid input.", {"fields": {"reason": ["Enter 10 to 2000 characters."]}}, "400"
)
KEY_REQUIRED = error_example("idempotency_key_required", "The Idempotency-Key header is required.", {}, "400")
CANNOT_DECIDE = error_example(
    "invalid_status_transition",
    "This listing is published, so you can't approve it.",
    {"from": "published", "to": "published"},
    "409",
)
SELLER_NOT_ACTIVE = error_example("seller_not_active", "The seller's account is not active.", {}, "409")
FILE_NOT_AVAILABLE = error_example(
    "file_not_available", "A file of this listing is missing or not clean. Reject the listing.", {}, "409"
)


class QueuePagination(CursorPagination):
    ordering = ("submitted_at", "id")


class AdminListingsView(ListAPIView[AgentListing]):
    permission_classes = REVIEWER
    serializer_class = s.AdminListingCardSerializer
    pagination_class = QueuePagination

    def get_queryset(self) -> QuerySet[AgentListing]:
        status = self.request.query_params.get("status") or ListingStatus.PENDING_REVIEW
        if status not in review.REVIEWABLE:
            raise DomainError("validation_error", "Invalid input.", 400, {"fields": {"status": ["Unknown status."]}})
        return review.queue(status)

    @schema(
        operation_id="admin_marketplace_listings",
        parameters=[
            OpenApiParameter("status", str, enum=list(review.REVIEWABLE), description="Default `pending_review`.")
        ],
        responses={200: s.AdminListingCardSerializer(many=True)},
        examples=[BAD_STATUS, NO_PERMISSION],
        description="The review queue, oldest submission first. Drafts that were never submitted are not listed.",
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class AdminListingView(APIView):
    permission_classes = REVIEWER

    @schema(
        operation_id="admin_marketplace_listing_detail",
        responses={200: s.AdminListingSerializer},
        examples=[NO_PERMISSION, NOT_FOUND],
        description="The submitted listing, the version on sale (`published_version`) to compare it with, the seller "
        "and the scan result of the package.",
    )
    def get(self, request: Request, listing_id: str) -> Response:
        return Response(s.AdminListingSerializer(review.get(listing_id)).data)


class AdminListingDecisionView(APIView):
    permission_classes = REVIEWER

    @schema(
        operation_id="admin_marketplace_listing_decision",
        request=s.DecisionSerializer,
        responses={200: s.AdminListingCardSerializer},
        examples=[
            OpenApiExample(
                "reject",
                value={"decision": "reject", "reason": "The samples don't match the description.", "version": 3},
                request_only=True,
            ),
            BAD_REASON,
            KEY_REQUIRED,
            NO_PERMISSION,
            NOT_FOUND,
            CANNOT_DECIDE,
            VERSION_CONFLICT,
            SELLER_NOT_ACTIVE,
            FILE_NOT_AVAILABLE,
        ],
        description="Approve or reject a listing in `pending_review`, suspend a `published` one, or reinstate a "
        "`suspended` one. Rejecting an edit leaves the earlier version on sale.",
    )
    @idempotent()
    def post(self, request: Request, listing_id: str) -> Response:
        listing = review.get(listing_id)
        body = s.DecisionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = body.validated_data
        listing = review.decide(
            listing,
            data["decision"],
            actor=cast("User", request.user),
            reason=data["reason"],
            version=data.get("version"),
        )
        return Response(s.AdminListingCardSerializer(listing).data)
