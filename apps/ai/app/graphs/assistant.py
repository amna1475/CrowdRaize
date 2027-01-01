"""The investor assistant graph (ASST-F02): portfolio -> classify -> resolve startups -> plan -> call tools.

The model only labels the question. Startups, tools and limits are chosen by code, so no text in a question, a Jira
title or a Notion page can trigger a call. Questions, answers and tool data are never logged."""

import asyncio
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol
from uuid import UUID

import structlog
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, StringConstraints

from app.auth import RequestContext
from app.errors import ApiError
from app.gateway.schemas import DataBlock, StructuredRequest
from app.gateway.service import Gateway
from app.graphs import assistant_answer
from app.graphs import assistant_routing as routing
from app.graphs.assistant_tools import NotInPortfolio, ToolUnavailable

logger = structlog.get_logger(__name__)

CLASSIFY_TASK = "assistant_classify"
CLASSIFY_SCHEMA = "ai/assistant_intent.v1"
PROMPT_VERSION = "v1"
REFUSAL = "I can only discuss startups in your portfolio."
NO_PORTFOLIO = "You have no investments or open deals yet."
PARALLEL_CALLS = 4


class Core(Protocol):
    async def portfolio(self) -> dict[str, Any]: ...

    async def call(self, tool: str, startup_id: str, args: dict[str, str]) -> dict[str, Any]: ...


class HistoryItem(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=4000)


class AskRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    startup_id: UUID | None = None
    history: list[HistoryItem] = Field(default_factory=list, max_length=6)
    model_override: str | None = None
    token_budget: int | None = Field(default=None, gt=0)


@dataclass
class State:
    question: str
    portfolio: list[dict[str, Any]] = field(default_factory=list)
    others: list[str] = field(default_factory=list)
    labels: dict[str, Any] = field(default_factory=dict)
    startups: list[dict[str, Any]] = field(default_factory=list)
    pairs: list[tuple[str, dict[str, Any], dict[str, str]]] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    results: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    model: str = ""
    refusal: str = ""


def _emit(event: str, **data: Any) -> None:
    get_stream_writer()({"event": event, **data})


def build(body: AskRequest, ctx: RequestContext, gateway: Gateway, core: Core) -> Any:
    def load_portfolio(state: State) -> dict[str, Any]:
        found = asyncio.run(core.portfolio())
        portfolio, others = found["startups"], found.get("other_startup_names", [])
        if not portfolio:
            return {"refusal": NO_PORTFOLIO}
        wanted = str(body.startup_id) if body.startup_id else None
        if wanted and not any(s["id"] == wanted for s in portfolio):
            return {"refusal": REFUSAL}
        if routing.names_outsider(state.question, others, [s["name"] for s in portfolio]):
            return {"refusal": REFUSAL}
        return {"portfolio": portfolio, "others": others}

    def classify(state: State) -> dict[str, Any]:
        request = StructuredRequest(
            task=CLASSIFY_TASK,
            prompt_id=CLASSIFY_TASK,
            prompt_version=PROMPT_VERSION,
            schema_id=CLASSIFY_SCHEMA,
            data_blocks=[
                DataBlock(source="question", content=state.question),
                DataBlock(source="portfolio", content="\n".join(s["name"] for s in state.portfolio)),
            ],
        )
        try:
            response = gateway.structured(request, ctx)
        except ApiError as exc:
            if exc.code != "ai_invalid_output":
                raise
            labels = {"intents": ["general"], "startup_mentions": [], "search_query": None, "wants_advice": False}
            return {"labels": labels, "usage": exc.details["usage"]}
        return {"labels": response["output"], "usage": response["usage"], "model": response["model"]}

    def resolve_startups(state: State) -> dict[str, Any]:
        matched = routing.match_mentions(state.question, state.labels["startup_mentions"], state.portfolio)
        if matched is None:
            return {"refusal": REFUSAL}
        if body.startup_id:
            matched = [s for s in state.portfolio if s["id"] == str(body.startup_id)]
        return {"startups": matched}

    def plan(state: State) -> dict[str, Any]:
        intents = list(dict.fromkeys(state.labels["intents"]))
        pairs, omitted = routing.plan(intents, state.startups, state.labels["search_query"])
        _emit("intent", intents=intents, startups=[{"id": s["id"], "name": s["name"]} for s in state.startups])
        return {"pairs": pairs, "omitted": omitted}

    async def _call_all(
        pairs: list[tuple[str, dict[str, Any], dict[str, str]]],
    ) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
        limit = asyncio.Semaphore(PARALLEL_CALLS)

        async def call(
            tool: str, startup: dict[str, Any], args: dict[str, str]
        ) -> tuple[dict[str, Any], dict[str, Any] | None]:
            async with limit:
                started = time.perf_counter()
                ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                result: dict[str, Any] | None = None
                try:
                    result = await core.call(tool, startup["id"], args)
                    ok, reason = bool(result["ok"]), result.get("reason")
                except NotInPortfolio:
                    ok, reason = False, "not_in_portfolio"
                except ToolUnavailable:
                    ok, reason = False, "unavailable"
                record = {
                    "tool": tool,
                    "startup_id": startup["id"],
                    "args": args,
                    "ts": ts,
                    "ok": ok,
                    "reason": reason,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                }
                return record, result

        return list(await asyncio.gather(*(call(*pair) for pair in pairs)))

    def call_tools(state: State) -> dict[str, Any]:
        done = asyncio.run(_call_all(state.pairs))
        for record, _ in done:
            logger.info(
                "assistant.tool_call",
                request_id=ctx.request_id,
                tool=record["tool"],
                startup_id=record["startup_id"],
                arg_names=sorted(record["args"]),  # values can come from the question; the stored log has them
                called_at=record["ts"],
                ok=record["ok"],
                reason=record["reason"],
                duration_ms=record["duration_ms"],
            )
            _emit("tool_call", **record)
        calls = [record for record, _ in done]
        if any(record["reason"] == "not_in_portfolio" for record in calls):
            return {"calls": calls, "refusal": REFUSAL}
        return {"calls": calls, "results": [result for _, result in done if result is not None]}

    def refuse(state: State) -> dict[str, Any]:
        _emit("refusal", text=state.refusal, usage=state.usage, model=state.model)
        return {}

    def done(state: State) -> dict[str, Any]:
        _emit(
            "results",
            results=state.results,
            calls=state.calls,
            intents=list(dict.fromkeys(state.labels["intents"])),
            truncated=bool(state.omitted),
            omitted=state.omitted,
            advice=routing.is_advice(state.question, state.labels["wants_advice"]),
            usage=state.usage,
            model=state.model,
        )
        return {}

    def unless_refused(node: str) -> Any:
        return lambda state: "refuse" if state.refusal else node

    graph = StateGraph(State)
    for node in (load_portfolio, classify, resolve_startups, plan, call_tools, refuse, done):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "load_portfolio")
    for source, target in (
        ("load_portfolio", "classify"),
        ("resolve_startups", "plan"),
        ("call_tools", "done"),
    ):
        graph.add_conditional_edges(source, unless_refused(target), ["refuse", target])
    graph.add_edge("classify", "resolve_startups")
    graph.add_edge("plan", "call_tools")
    graph.add_edge("refuse", END)
    graph.add_edge("done", END)
    return graph.compile()


def route(body: AskRequest, ctx: RequestContext, gateway: Gateway, core: Core) -> Iterator[dict[str, Any]]:
    """Events `intent`, `tool_call`* and then `results`; or `refusal`."""
    graph = build(body, ctx, gateway, core)
    yield from graph.stream(State(question=body.question), stream_mode="custom")
    logger.info("assistant.routed", request_id=ctx.request_id)


def run(body: AskRequest, ctx: RequestContext, gateway: Gateway, core: Core) -> Iterator[dict[str, Any]]:
    """The whole exchange (ASST-F03): `intent`, `tool_call`*, `token`*, `done`; or `error`."""
    try:
        for event in route(body, ctx, gateway, core):
            if event["event"] == "refusal":
                yield {"event": "token", "text": event["text"]}
                yield assistant_answer.done(
                    model=event["model"], usage=event["usage"], intents=[], sources=[], refused=True
                )
            elif event["event"] == "results":
                yield from assistant_answer.answer(body, ctx, gateway, event)
            else:
                yield event
    except (ToolUnavailable, NotInPortfolio):
        raise ApiError("ai_unavailable", "The assistant could not read your portfolio.", 503) from None
