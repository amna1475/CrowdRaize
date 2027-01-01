"""The answer graph (ADVS-F03): guard -> retrieve -> score -> documents, web or an honest "not enough"."""

import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal
from uuid import UUID

import structlog
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, StringConstraints, field_validator

from app.auth import RequestContext
from app.config import Settings
from app.errors import ApiError
from app.gateway.schemas import DataBlock, LLMRequest, StructuredRequest
from app.gateway.service import Gateway
from app.providers.embeddings import get_embedder
from app.providers.web_search import WebResult
from app.rag import citations, li11, retrieval, scoring, web
from app.vectorstore import VectorStore

logger = structlog.get_logger(__name__)

TASK = "advisory_answer"
PROMPT_VERSION = "v1"
NONE_ANSWER = "I don't have enough information to answer that reliably."
HISTORY_CHARS = 4000
CLASSIFY_TASK = "advisory_classify"
CLASSIFY_SCHEMA = "ai/advisory_classify.v1"
FORCED_WEB = ("market", "competitor")


class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class AnswerRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    mode: Literal["investor_dd", "founder_advisor", "mentor"]
    startup_id: UUID
    startup_name: str = Field(min_length=1, max_length=200)
    industry: str | None = None
    collections: list[str] = Field(min_length=1, max_length=2)
    history: list[HistoryItem] = Field(default_factory=list, max_length=10)
    other_startup_names: list[str] = Field(default_factory=list, max_length=200)
    threshold: float | None = Field(default=None, ge=0, le=1)
    top_k: int | None = Field(default=None, ge=1, le=20)
    model_override: str | None = None
    token_budget: int | None = Field(default=None, gt=0)

    @field_validator("other_startup_names")
    @classmethod
    def short_names(cls, value: list[str]) -> list[str]:
        if any(len(name) > 120 for name in value):
            raise ValueError("names are at most 120 characters")
        return value


@dataclass
class GraphState:
    question: str
    mode: str
    collections: list[str]
    chunks: list[retrieval.Chunk] = field(default_factory=list)
    confidence: float = 0.0
    route: str = "none"
    web_results: list[WebResult] = field(default_factory=list)
    citations: list[dict[str, str]] = field(default_factory=list)
    advice_requested: bool = False
    classification: dict[str, Any] | None = None
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})
    model: str = ""
    refused: bool = False
    failed: bool = False


def _mentions(text: str, name: str) -> list[tuple[int, int]]:
    """Where `name` appears as a whole word, in any case."""
    return [m.span() for m in re.finditer(rf"(?<!\w){re.escape(name.strip())}(?!\w)", text, re.IGNORECASE)]


def _names_other_startup(question: str, names: list[str], own_name: str) -> bool:
    """A mention that is only part of this startup's own name ("Acme" in "Acme Pay") does not count."""
    own = _mentions(question, own_name)
    return any(
        not any(first <= start and end <= last for first, last in own)
        for name in names
        if len(name.strip()) >= 3
        for start, end in _mentions(question, name)
    )


def _token(text: str) -> None:
    get_stream_writer()({"event": "token", "text": text})


def _without_name(text: str, name: str) -> str:
    stripped = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "", text, flags=re.IGNORECASE)
    return " ".join(stripped.split())


def build(body: AnswerRequest, ctx: RequestContext, gateway: Gateway, store: VectorStore, settings: Settings) -> Any:
    def guard(state: GraphState) -> dict[str, Any]:
        if state.mode != "investor_dd":
            return {}
        if _names_other_startup(state.question, body.other_startup_names, body.startup_name):
            _token(f"I can only answer about {body.startup_name}.")
            return {"refused": True}
        return {"advice_requested": li11.is_advice_request(state.question)}

    def classify(state: GraphState) -> dict[str, Any]:
        """Founder mode only. A failure means "other": it never fails the answer."""
        try:
            response = gateway.structured(
                StructuredRequest(
                    task=CLASSIFY_TASK,
                    prompt_id=CLASSIFY_TASK,
                    prompt_version=PROMPT_VERSION,
                    schema_id=CLASSIFY_SCHEMA,
                    input={"industry": body.industry or "unknown"},
                    data_blocks=[DataBlock(source="question", content=state.question)],
                ),
                ctx,
            )
        except Exception as exc:
            code = exc.code if isinstance(exc, ApiError) else type(exc).__name__
            logger.warning("rag.classify_failed", error_code=code)
            return {"classification": {"category": "other", "search_query": "", "fallback": True}}
        return {"classification": {**response["output"], "fallback": False}, "usage": response["usage"]}

    def _forced(state: GraphState) -> bool:
        return state.classification is not None and state.classification["category"] in FORCED_WEB

    def _query(state: GraphState) -> str:
        if not _forced(state):
            return state.question
        assert state.classification is not None  # noqa: S101 - _forced checked it
        query = _without_name(state.classification["search_query"], body.startup_name)
        return query or _without_name(state.question[:200], body.startup_name)

    def retrieve(state: GraphState) -> dict[str, Any]:
        hint = next((item.content for item in reversed(body.history) if item.role == "user"), None)
        chunks = retrieval.retrieve(
            state.question,
            state.collections,
            store=store,
            embedder=get_embedder(settings),
            top_k=body.top_k or settings.rag_top_k,
            history_hint=hint,
        )
        return {"chunks": chunks}

    def score(state: GraphState) -> dict[str, Any]:
        value = scoring.confidence([chunk.similarity for chunk in state.chunks])
        threshold = settings.rag_confidence_threshold if body.threshold is None else body.threshold
        return {"confidence": value, "route": scoring.route(value, threshold)}

    def web_search(state: GraphState) -> dict[str, Any]:
        results = web.search(_query(state), settings=settings)
        if state.route == "kb":  # a founder's market or competitor question the documents already cover
            return {"web_results": results}
        return {"web_results": results, "route": "web" if results else "none"}

    def answer_none(state: GraphState) -> dict[str, Any]:
        if state.advice_requested:
            _token(li11.LI11_REFUSAL + " ")
        _token(NONE_ANSWER)
        return {"route": "none", "citations": []}

    def answer(state: GraphState) -> dict[str, Any]:
        chunks = [c for c in state.chunks if c.similarity >= settings.rag_chunk_min_sim]
        if state.mode == "founder_advisor":  # both sources, documents first
            blocks, cited = citations.build(chunks, state.web_results)
        elif state.route == "kb":
            blocks, cited = citations.build(chunks, [])
        else:
            blocks, cited = citations.build([], state.web_results)
        history: list[dict[str, str]] = []
        used = 0
        for number, item in reversed(list(enumerate(body.history, start=1))):
            used += len(item.content)
            if used > HISTORY_CHARS:
                break
            history.insert(0, {"source": f"history.{number}", "content": f"{item.role}: {item.content}"})
        frames = _model_frames(state, blocks, history, cited)
        writer = get_stream_writer()
        started = False
        for event, data in frames:
            if not started and state.advice_requested and event == "token":
                _token(li11.LI11_REFUSAL + " ")
                started = True
            if event == "token":
                writer({"event": "token", "text": data["text"]})
            elif event == "error":
                writer({"event": "error", **data})
                return {"failed": True}
            elif event == "done":
                usage = {key: state.usage[key] + data["usage"][key] for key in state.usage}
                return {"citations": cited, "usage": usage, "model": data["model"]}
        return {"failed": True}

    def _model_frames(
        state: GraphState,
        blocks: list[dict[str, str]],
        history: list[dict[str, str]],
        cited: list[dict[str, str]],
    ) -> Iterator[tuple[str, dict[str, Any]]]:
        """The gateway's SSE frames. When the prompt is over budget, history goes first, then the weakest source."""
        while True:
            request = LLMRequest(
                task=TASK,
                prompt_id=TASK,
                prompt_version=PROMPT_VERSION,
                input={
                    "mode": state.mode,
                    "startup_name": body.startup_name,
                    "route": state.route,
                    "advice_requested": state.advice_requested,
                    "has_chunks": any(c["type"] == "chunk" for c in cited),
                    "has_web": any(c["type"] == "web" for c in cited),
                },
                data_blocks=[
                    DataBlock(**block)
                    for block in [{"source": "question", "content": state.question}, *history, *blocks]
                ],
                model_override=body.model_override,
            )
            try:
                frames = gateway.stream(request, ctx)
                break
            except ApiError as exc:
                if exc.code != "token_budget_exceeded" or not (history or len(blocks) > 1):
                    raise
                if history:
                    history.pop(0)
                else:
                    blocks.pop()
                    cited.pop()
        for frame in frames:
            head, _, data = frame.partition("\n")
            yield head.removeprefix("event: "), json.loads(data.removeprefix("data: ").strip())

    graph = StateGraph(GraphState)
    graph.add_node("guard", guard)
    graph.add_node("classify", classify)
    graph.add_node("retrieve", retrieve)
    graph.add_node("score", score)
    graph.add_node("web_search", web_search)
    graph.add_node("answer_kb", answer)
    graph.add_node("answer_web", answer)
    graph.add_node("answer_none", answer_none)
    graph.add_edge(START, "guard")
    graph.add_conditional_edges(
        "guard",
        lambda s: END if s.refused else "classify" if s.mode == "founder_advisor" else "retrieve",
        [END, "classify", "retrieve"],
    )
    graph.add_edge("classify", "retrieve")
    graph.add_edge("retrieve", "score")
    graph.add_conditional_edges(
        "score",
        lambda s: "web_search" if s.route != "kb" or _forced(s) else "answer_kb",
        ["answer_kb", "web_search"],
    )
    graph.add_conditional_edges(
        "web_search",
        lambda s: "answer_kb" if s.route == "kb" else "answer_web" if s.web_results else "answer_none",
        ["answer_kb", "answer_web", "answer_none"],
    )
    for node in ("answer_kb", "answer_web", "answer_none"):
        graph.add_edge(node, END)
    return graph.compile()


def check_collections(body: AnswerRequest) -> None:
    own = f"startup_{body.startup_id}"
    allowed = {own} if body.mode == "investor_dd" else {own, "kb_global"}
    if own not in body.collections or not set(body.collections) <= allowed:
        raise ApiError(
            "collection_not_allowed",
            "This collection is not allowed.",
            400,
            {"collections": body.collections},
        )


def run(
    body: AnswerRequest, ctx: RequestContext, gateway: Gateway, store: VectorStore, settings: Settings
) -> Iterator[dict[str, Any]]:
    """Events `token`*, `meta`, `done`; or `error`. Nothing about the question or the answer is logged."""
    check_collections(body)
    started = time.perf_counter()
    final: dict[str, Any] = {}
    graph = build(body, ctx, gateway, store, settings)
    state = GraphState(question=body.question, mode=body.mode, collections=list(dict.fromkeys(body.collections)))
    for kind, value in graph.stream(state, stream_mode=["custom", "values"]):
        if kind == "custom":
            yield value
        else:
            final = value
    if final.get("failed"):
        return
    route = "none" if final.get("refused") else final["route"]
    meta = {
        "route": route,
        "confidence": 0.0 if final.get("refused") else final["confidence"],
        "citations": final.get("citations", []),
        "advisory_scope": "information_only",
        "mode": body.mode,
        "retrieved": len(final.get("chunks", [])),
        "web_results": len(final.get("web_results", [])),
    }
    if body.mode == "founder_advisor" and final.get("classification"):
        # The search query is never returned.
        meta["classification"] = {key: final["classification"][key] for key in ("category", "fallback")}
    yield {"event": "meta", **meta}
    yield {
        "event": "done",
        "model": final.get("model") or None,
        "prompt_id": TASK,
        "prompt_version": PROMPT_VERSION,
        "usage": final.get("usage", {"input_tokens": 0, "output_tokens": 0}),
        "ai_generated": True,
        "advisory_scope": "information_only",
    }
    logger.info(
        "rag.answered",
        request_id=ctx.request_id,
        mode=body.mode,
        startup_id=str(body.startup_id),
        route=route,
        confidence=meta["confidence"],
        retrieved=meta["retrieved"],
        web_results=meta["web_results"],
        advice_requested=final.get("advice_requested", False),
        refused=final.get("refused", False),
        model=final.get("model", ""),
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
