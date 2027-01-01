"""Advisory session endpoints (ADVS-F04)."""

import json
from typing import Any, cast

from django.db.models import QuerySet
from django.http import StreamingHttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from rest_framework.generics import ListAPIView
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import User
from crowdraise.advisory import feasibility, services
from crowdraise.advisory import serializers as s
from crowdraise.advisory.models import AdvisorySession
from crowdraise.onboarding.api.docs import schema
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import AIUserThrottle, GlobalUserThrottle

ERRORS = [
    (403, "forbidden_role", "Your account type cannot use this feature."),
    (404, "not_found", "Not found."),
    (400, "validation_error", "Invalid input."),
]
STREAM_ERRORS = [
    (404, "not_found", "Not found."),
    (400, "validation_error", "Invalid input."),
    (409, "message_in_progress", "Another message is still being answered."),
    (429, "ai_quota_exceeded", "You have used today's AI allowance."),
    (429, "rate_limited", "Too many requests."),
    (502, "ai_invalid_output", "The AI returned an invalid answer."),
    (503, "ai_unavailable", "The AI service is temporarily unavailable."),
    (503, "ai_paused", "This AI feature is paused."),
]


FEASIBILITY_EXAMPLE = {
    "startup_id": "0b8f4a52-6c1e-4d0b-9f57-2a1d3c4e5f60",
    "version": 3,
    "context_version": 5,
    "generated_at": "2026-12-02T10:00:00Z",
    "score": 72,
    "verdict": "strong",
    "verdict_note": feasibility.VERDICT_NOTE,
    "sections": {
        "financial": {
            "unit_economics": {},
            "revenue_streams": [],
            "use_of_funds": [{"item": "Engineering", "pct": "60.00"}],
            "projection": [],
            "assumptions": [],
            "break_even_month": {"value": 14, "basis": "Projection"},
        },
        "legal_regulatory": {"items": []},
        "operational": {"team_gaps": [], "milestones": []},
    },
    "facts": {"startup_name": "Acme", "funding_ask_minor": 75000000, "currency": "USD", "equity_pct": "10.00"},
    "assumptions_and_gaps": [],
    "download_url": None,
    "download_expires_at": None,
    "ai_generated": True,
    "ai_model": "model-id",
    "ai_prompt_version": "artifact_feasibility@v1",
    "advisory_scope": "information_only",
}


def _examples(errors: list[tuple[int, str, str]]) -> list[OpenApiExample]:
    return [
        OpenApiExample(
            code,
            value={"error": {"code": code, "message": message, "details": {}, "request_id": "req-1"}},
            response_only=True,
            status_codes=[str(status)],
        )
        for status, code, message in errors
    ]


class EventStreamRenderer(BaseRenderer):
    """Lets a client ask for `text/event-stream`; only errors raised before the stream are ever rendered here."""

    media_type = "text/event-stream"
    format = "sse"

    def render(self, data: Any, accepted_media_type: str | None = None, renderer_context: Any = None) -> bytes:
        if renderer_context:  # the body is the JSON error envelope, so label it as such
            renderer_context["response"]["Content-Type"] = "application/json"
        return json.dumps(data).encode()


class SessionListCreateView(ListAPIView[AdvisorySession]):
    serializer_class = s.SessionSerializer
    pagination_class = CursorPagination
    throttle_classes = (GlobalUserThrottle,)

    def get_queryset(self) -> QuerySet[AdvisorySession]:
        startup_id = self.request.query_params.get("startup_id")
        return services.list_sessions(cast("User", self.request.user), startup_id)

    @schema(
        operation_id="advisory_sessions_list",
        parameters=[OpenApiParameter("startup_id", OpenApiTypes.UUID, required=False)],
        responses=s.SessionSerializer(many=True),
        examples=_examples(ERRORS),
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    @schema(
        operation_id="advisory_sessions_create",
        request=s.SessionCreateSerializer,
        responses={201: s.SessionSerializer},
        examples=_examples(
            [*ERRORS, (409, "session_limit_reached", "You have too many conversations about this startup.")]
        ),
    )
    def post(self, request: Request) -> Response:
        body = s.SessionCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        session = services.create_session(
            cast("User", request.user), body.validated_data["startup_id"], body.validated_data["mode"]
        )
        return Response(s.SessionSerializer(session).data, status=201)


class SessionDetailView(APIView):
    throttle_classes = (GlobalUserThrottle,)

    @schema(operation_id="advisory_sessions_retrieve", responses=s.SessionDetailSerializer, examples=_examples(ERRORS))
    def get(self, request: Request, session_id: str) -> Response:
        session = services.get_session(cast("User", request.user), session_id)
        rows, truncated = services.messages(session)
        data = dict(s.SessionSerializer(session).data)
        data["messages"] = s.MessageSerializer(rows, many=True).data
        data["messages_truncated"] = truncated
        return Response(data)


class MessageCreateView(APIView):
    throttle_classes = (GlobalUserThrottle, AIUserThrottle)
    renderer_classes = (JSONRenderer, EventStreamRenderer)

    @schema(
        operation_id="advisory_messages_create",
        request=s.MessageCreateSerializer,
        responses={(200, "text/event-stream"): OpenApiResponse(OpenApiTypes.STR)},
        description="Server-sent events: `token` (`{text}`, zero or more), then `meta` (`{route, confidence, "
        "citations, advisory_scope, mode, retrieved, web_results}`), then `done` (`{message_id, session_id, title, "
        "route, confidence, ai_generated, advisory_scope, ai_model, ai_prompt_version, usage}`). A failure after the "
        "stream started is one `error` event (`{code, message}`) and nothing is stored.",
        examples=_examples(STREAM_ERRORS),
    )
    def post(self, request: Request, session_id: str) -> StreamingHttpResponse:
        body = s.MessageCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        stream = services.send_message(cast("User", request.user), session_id, body.validated_data["content"])
        response = StreamingHttpResponse(_Frames(stream), content_type="text/event-stream; charset=utf-8")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class FeasibilityView(APIView):
    throttle_classes = (GlobalUserThrottle,)

    @schema(
        operation_id="startups_feasibility",
        responses=OpenApiTypes.OBJECT,
        examples=[
            OpenApiExample("report", value=FEASIBILITY_EXAMPLE, response_only=True, status_codes=["200"]),
            *_examples(
                [
                    (404, "not_found", "Not found."),
                    (404, "feasibility_not_found", "The feasibility report isn't available yet."),
                ]
            ),
        ],
    )
    def get(self, request: Request, startup_id: str) -> Response:
        response = Response(feasibility.report(cast("User", request.user), startup_id))
        response["Cache-Control"] = "private, no-store"
        return response


class _Frames:
    """SSE encoding that keeps `close`, so Django releases the session lock even if nothing was read."""

    def __init__(self, stream: services.MessageStream) -> None:
        self.stream = stream

    def __iter__(self) -> Any:
        for event, data in self.stream:
            yield f"event: {event}\ndata: {json.dumps(data)}\n\n"

    def close(self) -> None:
        self.stream.close()
