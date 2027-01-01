"""POST /v1/graphs/assistant (ASST-F03), server-sent events."""

import itertools
import json
from collections.abc import Iterator
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.auth import RequestContext, request_context
from app.errors import ApiError
from app.graphs import assistant
from app.graphs.assistant_tools import ToolClient

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/v1/graphs")
Context = Annotated[RequestContext, Depends(request_context)]


def _frame(event: dict[str, Any]) -> str:
    data = {key: value for key, value in event.items() if key != "event"}
    return f"event: {event['event']}\ndata: {json.dumps(data)}\n\n"


def _guarded(events: Iterator[dict[str, Any]]) -> Iterator[str]:
    try:
        for event in events:
            yield _frame(event)
    except ApiError as exc:
        yield _frame({"event": "error", "code": exc.code, "message": exc.message})
    except Exception as exc:
        logger.error("assistant.stream_failed", error=type(exc).__name__)
        yield _frame({"event": "error", "code": "ai_unavailable", "message": "The AI service failed."})


@router.post("/assistant")
def ask(body: assistant.AskRequest, ctx: Context, request: Request) -> StreamingResponse:
    if ctx.user_id is None:  # the investor is whoever Core signed into the request
        raise ApiError("unauthenticated", "Authentication required.", 401)
    state = request.app.state
    core = ToolClient(state.settings, ctx.user_id, ctx.request_id)
    events = assistant.run(body, ctx, state.gateway, core)
    first = next(events)  # failures before the first event are plain JSON errors
    return StreamingResponse(
        _guarded(itertools.chain([first], events)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )
