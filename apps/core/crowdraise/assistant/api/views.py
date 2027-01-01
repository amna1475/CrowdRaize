"""The investor's ask and history endpoints (ASST-F03), and the internal GET-only tool endpoints the AI service calls
(ASST-F01), which are never part of the public API schema."""

import json
import uuid
from typing import Any, cast

from django.db.models import QuerySet
from django.http import StreamingHttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework.generics import ListAPIView
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.advisory.services import MessageStream
from crowdraise.advisory.views import EventStreamRenderer
from crowdraise.assistant import portfolio, services, tools
from crowdraise.assistant.api import serializers as s
from crowdraise.assistant.models import AssistantMessage
from crowdraise.onboarding.api.docs import schema
from crowdraise.platform.errors import DomainError
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.service_auth import IsService, ServiceJWTAuthentication
from crowdraise.platform.service_jwt import Claims
from crowdraise.platform.throttling import AIUserThrottle, GlobalUserThrottle
from crowdraise.startups.models import Startup

FIXED_PARAMS = frozenset({"investor_id", "startup_id"})


def _uuid(params: Any, name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(params.get(name, "")))
    except ValueError:
        raise DomainError("validation_error", "Invalid input.", 400, {"fields": {name: ["Must be a UUID."]}}) from None


def _unknown(params: Any, allowed: frozenset[str]) -> None:
    extra = sorted(set(params) - allowed)
    if extra:
        fields = {name: ["Unknown argument."] for name in extra}
        raise DomainError("validation_error", "Invalid input.", 400, {"fields": fields})


class _AssistantView(APIView):
    authentication_classes = (ServiceJWTAuthentication,)
    permission_classes = (IsService,)
    throttle_classes = ()

    def investor(self, request: Request) -> User:
        """The investor named in the query: the same user the token is for, active and an investor right now."""
        claims = cast("Claims", request.auth)
        investor_id = _uuid(request.query_params, "investor_id")
        if claims.iss != "ai" or claims.sub != str(investor_id):
            raise DomainError("forbidden", "This token cannot read that investor's data.", 403)
        user = User.objects.filter(pk=investor_id).first()
        if user is None or user.role != Role.INVESTOR:
            raise DomainError("forbidden_role", "Your account type cannot use this feature.", 403)
        if user.status != UserStatus.ACTIVE:
            raise DomainError("account_not_active", "Your account is not active.", 403)
        return user


class PortfolioView(_AssistantView):
    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        investor = self.investor(request)
        _unknown(request.query_params, frozenset({"investor_id"}))
        startups = [{"id": str(s.id), "name": s.name, "basis": s.basis} for s in portfolio.allowed_startups(investor)]
        owned = {s["name"].lower() for s in startups}
        # For the AI service's code check only (never sent to a model): a question naming one of these is refused.
        names = Startup.objects.exclude(pk__in=[s["id"] for s in startups]).values_list("name", flat=True).distinct()
        others = sorted(n for n in names if n.lower() not in owned)
        return Response({"startups": startups, "other_startup_names": others})


class ToolView(_AssistantView):
    @extend_schema(exclude=True)
    def get(self, request: Request, tool: str) -> Response:
        investor = self.investor(request)
        spec = tools.TOOLS.get(tool)
        if spec is None:
            raise DomainError("not_found", "Not found.", 404)
        params = request.query_params
        _unknown(params, FIXED_PARAMS | spec.args)
        args = {name: params.get(name, "").strip() for name in spec.args}
        missing = {name: ["This argument is required."] for name, value in args.items() if not value}
        if missing:
            raise DomainError("validation_error", "Invalid input.", 400, {"fields": missing})
        startup = portfolio.require(investor, _uuid(params, "startup_id"), tool)
        response = Response(tools.run(tool, startup, investor, args))
        response["Cache-Control"] = "no-store"
        return response


# --- the investor's endpoints (ASST-F03) --------------------------------------------------------------------


def _examples(*errors: tuple[int, str, str]) -> list[OpenApiExample]:
    return [
        OpenApiExample(
            code,
            value={"error": {"code": code, "message": message, "details": {}, "request_id": "req-1"}},
            response_only=True,
            status_codes=[str(status)],
        )
        for status, code, message in errors
    ]


FORBIDDEN = (403, "forbidden_role", "Your account type cannot use this feature.")
INVALID = (400, "validation_error", "Invalid input.")


class _Frames:
    """SSE encoding that keeps `close`, so Django frees the investor's lock even if nothing was read."""

    def __init__(self, stream: MessageStream) -> None:
        self.stream = stream

    def __iter__(self) -> Any:
        for event, data in self.stream:
            yield f"event: {event}\ndata: {json.dumps(data)}\n\n"

    def close(self) -> None:
        self.stream.close()


class AskView(APIView):
    throttle_classes = (GlobalUserThrottle, AIUserThrottle)
    renderer_classes = (JSONRenderer, EventStreamRenderer)

    @schema(
        operation_id="assistant_ask",
        request=s.AskSerializer,
        responses={(200, "text/event-stream"): OpenApiResponse(OpenApiTypes.STR)},
        description="Server-sent events, in order: `intent` (`{intents, startups: [{id, name}]}`), one `tool_call` "
        "(`{tool, startup_id, ok}`) per call, `token` (`{text}`), then `done` (`{message_id, thread_id, sources, "
        "freshness_note, refused, truncated, ai_generated, advisory_scope, disclaimer, ai_model, "
        "ai_prompt_version}`). A question about a startup outside the portfolio streams the refusal text with "
        "`refused: true` and no tool call. A failure after the stream started is one `error` event "
        "(`{code, message}`) and nothing is stored.",
        examples=_examples(
            FORBIDDEN,
            INVALID,
            (409, "assistant_busy", "Your last question is still being answered."),
            (429, "ai_quota_exceeded", "You have reached today's AI usage limit."),
            (429, "rate_limited", "Too many requests."),
            (503, "ai_unavailable", "The AI service is temporarily unavailable."),
            (503, "ai_paused", "This AI feature is paused."),
        ),
    )
    def post(self, request: Request) -> StreamingHttpResponse:
        user = cast("User", request.user)
        services.require_investor(user)
        body = s.AskSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        stream = services.ask(user, body.validated_data["question"], body.validated_data["startup_id"])
        response = StreamingHttpResponse(_Frames(stream), content_type="text/event-stream; charset=utf-8")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class _HistoryPagination(CursorPagination):
    ordering = ("-created_at", "role")  # an answer sorts before its question when both carry the same time


class HistoryView(ListAPIView[AssistantMessage]):
    serializer_class = s.MessageSerializer
    pagination_class = _HistoryPagination
    throttle_classes = (GlobalUserThrottle,)

    def get_queryset(self) -> QuerySet[AssistantMessage]:
        startup_id = None
        if self.request.query_params.get("startup_id"):
            startup_id = _uuid(self.request.query_params, "startup_id")
        return services.history(cast("User", self.request.user), startup_id)

    @schema(
        operation_id="assistant_history",
        parameters=[OpenApiParameter("startup_id", OpenApiTypes.UUID, required=False)],
        responses=s.MessageSerializer(many=True),
        examples=_examples(FORBIDDEN, INVALID),
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)
