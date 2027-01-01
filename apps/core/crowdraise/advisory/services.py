"""Advisory sessions and their messages (ADVS-F04). Only completed exchanges are stored."""

import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import structlog
from django.core.cache import cache
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from crowdraise import advisory
from crowdraise.accounts.models import Role
from crowdraise.advisory import access, rag
from crowdraise.advisory.models import AdvisoryMessage, AdvisorySession
from crowdraise.platform.errors import DomainError
from crowdraise.startups import services as startups
from crowdraise.startups.models import ModerationState, Startup

logger = structlog.get_logger(__name__)

MAX_SESSIONS = 100
MAX_MESSAGES = 200
HISTORY = 10
LOCK_SECONDS = 120
TITLE_CHARS = 60
SCOPE = "information_only"

Event = tuple[str, dict[str, Any]]


def create_session(user: Any, startup_id: Any, mode: str) -> AdvisorySession:
    startup = access.require_session_access(user, startup_id, mode)
    if AdvisorySession.objects.filter(user=user, startup=startup).count() >= MAX_SESSIONS:
        raise DomainError("session_limit_reached", "You have too many conversations about this startup.", 409)
    return AdvisorySession.objects.create(user=user, startup=startup, mode=mode)


def list_sessions(user: Any, startup_id: str | None) -> QuerySet[AdvisorySession]:
    access.require_role(user, Role.INVESTOR, Role.FOUNDER)
    mode = "investor_dd" if user.role == Role.INVESTOR else "founder_advisor"
    mine = AdvisorySession.objects.filter(user=user, mode=mode).select_related("startup")
    if startup_id is not None:
        return mine.filter(startup=access.require_session_access(user, startup_id, mode))
    used = Startup.objects.filter(pk__in=mine.values("startup_id")).exclude(moderation_state=ModerationState.REMOVED)
    if mode == "founder_advisor":
        allowed = list(used.filter(owner=user).values_list("pk", flat=True))
    else:
        allowed = list(used.filter(pk__in=startups.visible_to(user).values("pk")).values_list("pk", flat=True))
        allowed += [s.pk for s in used.exclude(pk__in=allowed) if advisory.has_access(user, s)]
    return mine.filter(startup_id__in=allowed)


def get_session(user: Any, session_id: Any) -> AdvisorySession:
    """The caller's session, if they may still use it."""
    session = None
    if startups._is_uuid(session_id):
        session = AdvisorySession.objects.filter(pk=session_id, user=user).select_related("startup").first()
    if session is None:
        raise DomainError("not_found", "Not found.", 404)
    access.require_session_access(user, session.startup, session.mode)
    return session


def messages(session: AdvisorySession) -> tuple[list[AdvisoryMessage], bool]:
    """The last `MAX_MESSAGES` in ascending order, and whether older ones were left out."""
    newest = list(session.messages.order_by("-created_at", "role")[: MAX_MESSAGES + 1])
    return newest[:MAX_MESSAGES][::-1], len(newest) > MAX_MESSAGES


def make_title(question: str) -> str:
    text = " ".join(question.split())
    return text if len(text) <= TITLE_CHARS else f"{text[:TITLE_CHARS]}…"


def send_message(user: Any, session_id: Any, content: str) -> "MessageStream":
    """Errors raised before the first AI event come out of this call, so they are ordinary JSON responses."""
    started = time.perf_counter()
    session = get_session(user, session_id)
    key = f"advisory:lock:{session.pk}"
    if not cache.add(key, "1", LOCK_SECONDS):
        raise DomainError("message_in_progress", "Another message is still being answered.", 409)

    def release() -> None:
        cache.delete(key)

    try:
        history = [{"role": m.role, "content": m.content} for m in messages(session)[0][-HISTORY:]]
        upstream = rag.answer(user, session.startup, session.mode, content, history)
        first = next(upstream, None)
        if first is None:
            raise DomainError("ai_unavailable", "The AI service is temporarily unavailable.", 503)
    except BaseException:
        release()
        raise
    return MessageStream(_relay(user, session, content, first, upstream, started), upstream, release)


class MessageStream:
    """The events of one exchange. `close` (called by Django, also on disconnect) ends the AI stream and frees the
    session lock."""

    def __init__(self, events: Iterator[Event], upstream: Iterator[rag.RagEvent], release: Callable[[], None]) -> None:
        self._events = events
        self._upstream = upstream
        self._release = release
        self._open = True

    def __iter__(self) -> Iterator[Event]:
        try:
            yield from self._events
        finally:
            self.close()

    def close(self) -> None:
        if not self._open:
            return
        self._open = False
        try:
            for iterator in (self._events, self._upstream):
                close = getattr(iterator, "close", None)
                if close is not None:
                    close()
        finally:
            self._release()


def _relay(
    user: Any,
    session: AdvisorySession,
    question: str,
    first: rag.RagEvent,
    upstream: Iterator[rag.RagEvent],
    started: float,
) -> Iterator[Event]:
    parts: list[str] = []
    meta: rag.RagMeta | None = None
    done: rag.RagDone | None = None
    event: rag.RagEvent | None = first
    try:
        while event is not None:
            if isinstance(event, rag.RagToken):
                parts.append(event.text)
                yield "token", {"text": event.text}
            elif isinstance(event, rag.RagMeta):
                meta = event
                yield (
                    "meta",
                    {
                        "route": event.route,
                        "confidence": event.confidence,
                        "citations": event.citations,
                        **event.extra,
                    },
                )
            else:
                done = event
            event = next(upstream, None)
        if meta is None or done is None:
            raise DomainError("ai_unavailable", "The AI service is temporarily unavailable.", 503)
    except DomainError as error:
        yield "error", {"code": error.code, "message": error.message}
        return
    except Exception:
        logger.exception("advisory.stream_failed", session_id=str(session.pk))
        yield "error", {"code": "internal_error", "message": "An unexpected error occurred."}
        return
    try:
        answer = _store(session, question, "".join(parts), meta, done)
    except Exception:
        logger.exception("advisory.store_failed", session_id=str(session.pk))
        yield "error", {"code": "internal_error", "message": "An unexpected error occurred."}
        return
    logger.info(
        "advisory.answered",
        session_id=str(session.pk),
        user_id=str(user.pk),
        startup_id=str(session.startup_id),
        mode=session.mode,
        route=meta.route,
        confidence=meta.confidence,
        # Not "..._tokens": the log redaction hides every key that contains "token".
        usage_in=done.usage.get("input_tokens", 0),
        usage_out=done.usage.get("output_tokens", 0),
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    yield (
        "done",
        {
            "message_id": str(answer.pk),
            "session_id": str(session.pk),
            "title": session.title,
            "route": meta.route,
            "confidence": meta.confidence,
            "ai_generated": True,
            "advisory_scope": SCOPE,
            "ai_model": answer.ai_model,
            "ai_prompt_version": answer.ai_prompt_version,
            "usage": done.usage,
        },
    )


def _store(
    session: AdvisorySession, question: str, answer: str, meta: rag.RagMeta, done: rag.RagDone
) -> AdvisoryMessage:
    with transaction.atomic():
        if not session.messages.exists():
            session.title = make_title(question)
        AdvisoryMessage.objects.create(session=session, role=AdvisoryMessage.Role.USER, content=question)
        row = AdvisoryMessage.objects.create(
            session=session,
            role=AdvisoryMessage.Role.ASSISTANT,
            content=answer,
            route=meta.route,
            confidence=Decimal(str(meta.confidence)),
            citations=meta.citations,
            ai_generated=True,
            ai_model=done.model[:80],
            ai_prompt_version=f"{done.prompt_id}@{done.prompt_version}"[:80],
            usage=done.usage,
        )
        session.last_message_at = timezone.now()
        session.save(update_fields=["title", "last_message_at", "updated_at"])
    return row
