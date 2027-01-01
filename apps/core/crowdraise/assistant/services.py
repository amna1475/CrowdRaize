"""Ask the assistant and keep the history (ASST-F03). The AI service writes the answer; Core relays it and stores the
exchange once it is complete. Questions, answers and tool data are never logged."""

import time
from collections.abc import Iterator
from typing import Any, cast
from uuid import UUID

import structlog
from django.core.cache import cache
from django.db import transaction
from django.db.models import QuerySet

from crowdraise.accounts.models import Role
from crowdraise.advisory.services import MessageStream
from crowdraise.assistant.models import AssistantMessage, AssistantThread
from crowdraise.platform import ai
from crowdraise.platform.errors import DomainError
from crowdraise.platform.views import TEXTS
from crowdraise.startups.models import Startup

logger = structlog.get_logger(__name__)

TASK = "assistant_answer"
AI_PATH = "/v1/graphs/assistant"
HISTORY_MESSAGES = 6
HISTORY_CHARS = 4000
LOCK_SECONDS = 180
UNAVAILABLE = "The AI service is temporarily unavailable."

Event = tuple[str, dict[str, Any]]


def require_investor(user: Any) -> None:
    if user.role != Role.INVESTOR:
        raise DomainError("forbidden_role", "Your account type cannot use this feature.", 403)


def _messages(investor: Any, startup_id: UUID | None) -> QuerySet[AssistantMessage]:
    mine = AssistantMessage.objects.filter(thread__investor=investor)
    if startup_id is None:
        return mine.filter(thread__startup__isnull=True)
    return mine.filter(thread__startup_id=startup_id)


def history(investor: Any, startup_id: UUID | None) -> QuerySet[AssistantMessage]:
    """The investor's own thread, readable even after the investment ended."""
    require_investor(investor)
    return _messages(investor, startup_id)


def ask(investor: Any, question: str, startup_id: UUID | None) -> MessageStream:
    """Errors raised before the first AI event come out of this call, so they are ordinary JSON responses. A startup
    outside the portfolio is not an error: the AI service answers with the refusal (ASST-A10)."""
    require_investor(investor)
    key = f"assistant:lock:{investor.pk}"
    if not cache.add(key, "1", LOCK_SECONDS):
        raise DomainError("assistant_busy", "Your last question is still being answered.", 409)

    def release() -> None:
        cache.delete(key)

    try:
        # A startup that does not exist has no thread of its own.
        thread_startup = startup_id if startup_id and Startup.objects.filter(pk=startup_id).exists() else None
        earlier = list(_messages(investor, thread_startup).order_by("-created_at", "role")[:HISTORY_MESSAGES])
        payload = {
            "question": question,
            "startup_id": str(startup_id) if startup_id else None,
            "history": [{"role": m.role, "content": m.content[:HISTORY_CHARS]} for m in reversed(earlier)],
        }
        upstream = ai.call_stream(TASK, AI_PATH, payload, user=investor)
        first = next(upstream, None)
        if first is None:
            raise DomainError("ai_unavailable", UNAVAILABLE, 503)
    except BaseException:
        release()
        raise
    events = _relay(investor, thread_startup, question, first, upstream)
    # ADVS's stream wrapper is typed for its own events; it only iterates and closes them.
    return MessageStream(events, cast("Any", upstream), release)


def _relay(
    investor: Any,
    startup_id: UUID | None,
    question: str,
    first: dict[str, Any],
    upstream: Iterator[dict[str, Any]],
) -> Iterator[Event]:
    started = time.perf_counter()
    parts: list[str] = []
    calls: list[dict[str, Any]] = []
    final: dict[str, Any] | None = None
    event: dict[str, Any] | None = first
    try:
        while event is not None:
            name = event.get("event")
            data = {key: value for key, value in event.items() if key != "event"}
            if name == "token":
                parts.append(data["text"])
                yield "token", {"text": data["text"]}
            elif name == "intent":
                yield "intent", {"intents": data["intents"], "startups": data["startups"]}
            elif name == "tool_call":
                calls.append(data)
                yield "tool_call", {"tool": data["tool"], "startup_id": data["startup_id"], "ok": data["ok"]}
            elif name == "done":
                final = data
            elif name == "error":
                yield "error", {"code": data.get("code", "ai_unavailable"), "message": data.get("message", UNAVAILABLE)}
                return
            event = next(upstream, None)
        if final is None:
            raise DomainError("ai_unavailable", UNAVAILABLE, 503)
        row = _store(investor, startup_id, question, "".join(parts), calls, final)
    except DomainError as error:
        yield "error", {"code": error.code, "message": error.message}
        return
    except Exception:
        logger.exception("assistant.stream_failed", user_id=str(investor.pk))
        yield "error", {"code": "internal_error", "message": "An unexpected error occurred."}
        return
    logger.info(
        "assistant.answered",
        user_id=str(investor.pk),
        message_id=str(row.pk),
        calls=len(calls),
        refused=row.refused,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    yield (
        "done",
        {
            "message_id": str(row.pk),
            "thread_id": str(row.thread_id),
            "sources": row.sources,
            "freshness_note": row.freshness_note,
            "refused": row.refused,
            "truncated": row.truncated,
            "ai_generated": True,
            "advisory_scope": "information_only",
            "disclaimer": TEXTS["ai_info_disclaimer"],
            "ai_model": row.ai_model,
            "ai_prompt_version": row.ai_prompt_version,
        },
    )


def _store(
    investor: Any,
    startup_id: UUID | None,
    question: str,
    answer: str,
    calls: list[dict[str, Any]],
    final: dict[str, Any],
) -> AssistantMessage:
    scope = AssistantThread.Scope.STARTUP if startup_id else AssistantThread.Scope.PORTFOLIO
    with transaction.atomic():
        thread = AssistantThread.objects.filter(investor=investor, startup=startup_id).first()
        if thread is None:  # one question at a time per investor, so no race
            thread = AssistantThread.objects.create(investor=investor, startup_id=startup_id, scope=scope)
        AssistantMessage.objects.create(thread=thread, role=AssistantMessage.Role.USER, content=question)
        return AssistantMessage.objects.create(
            thread=thread,
            role=AssistantMessage.Role.ASSISTANT,
            content=answer,
            intent=final["intents"],
            tool_calls=calls,
            sources=final["sources"],
            freshness_note=final["freshness_note"][:300],
            refused=final["refused"],
            advice_refused=final["advice_refused"],
            truncated=final["truncated"],
            ai_generated=True,
            ai_model=str(final["model"])[:80],
            ai_prompt_version=f"{final['prompt_id']}@{final['prompt_version']}"[:80],
        )
