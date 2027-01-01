"""The assistant's written answer (ASST-F03). The model writes the text; code adds what must be true: sources and
data age from the call log, the missing-integration sentence, the advice refusal and a check of every figure."""

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

from app.auth import RequestContext
from app.errors import ApiError
from app.gateway.schemas import DataBlock, LLMRequest
from app.gateway.service import Gateway
from app.rag import li11

if TYPE_CHECKING:
    from app.graphs.assistant import AskRequest

logger = structlog.get_logger(__name__)

TASK = "assistant_answer"
PROMPT_VERSION = "v1"
FIGURE_WARNING = "Please check these figures on the progress page."
SCOPE = "information_only"

_MARK = "<sources>"
_TOOL_NAME = re.compile(r"^[a-z_]{1,40}$")
_LIST_NUMBER = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
_FIGURE = re.compile(
    r"(?<![A-Za-z\d.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:\s?(k|m|bn|thousand|million|billion)\b)?", re.IGNORECASE
)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}


class SourceBlock:
    """Passes text through, holding back the trailing `<sources>` line even when it arrives in pieces."""

    def __init__(self) -> None:
        self._held = ""
        self._block: str | None = None

    def feed(self, piece: str) -> str:
        if self._block is not None:
            self._block += piece
            return ""
        self._held += piece
        at = self._held.find(_MARK)
        if at >= 0:
            out, self._block = self._held[:at].rstrip(), self._held[at:]
            self._held = ""
            return out
        partial = next((n for n in range(len(_MARK) - 1, 0, -1) if self._held.endswith(_MARK[:n])), 0)
        safe = len(self._held[: len(self._held) - partial].rstrip())
        out, self._held = self._held[:safe], self._held[safe:]
        return out

    def close(self) -> tuple[str, list[str]]:
        """What was still held, and the tool names the model listed."""
        rest = "" if self._block is not None else self._held.rstrip()
        listed = (self._block or "").removeprefix(_MARK).split("</sources>")[0]
        return rest, [name.strip() for name in listed.split(",") if name.strip()]


def _numbers(value: Any, key: str = "") -> Iterator[float]:
    """Every figure the data holds. Amounts in `_minor` units count only as dollars."""
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int | float):
        number = abs(value)  # "a loss of $5,000" is written without the sign
        yield number / 100 if key.endswith("_minor") else float(number)
    elif isinstance(value, str):
        yield from (float(n) for n in re.findall(r"\d+(?:\.\d+)?", value))
    elif isinstance(value, dict):
        for name, item in value.items():
            yield from _numbers(item, name)
            yield from _numbers(str(name))
    elif isinstance(value, list):
        yield float(len(value))
        for item in value:
            yield from _numbers(item, key)


def unsupported_figures(text: str, sources: list[Any]) -> int:
    """How many figures in `text` are not in the data, allowing for thousands separators, k/million and rounding."""
    known = [n for source in sources for n in _numbers(source)]
    missing = 0
    for whole, fraction, suffix in _FIGURE.findall(_LIST_NUMBER.sub("", text)):
        written = float(whole.replace(",", "") + fraction)
        scale = _SCALE.get(suffix.lower(), 1.0)
        places = max(len(fraction) - 1, 0)
        if not any(abs(round(n / scale, places) - written) < 1e-9 for n in known):
            missing += 1
    return missing


def _age(fetched_at: str, now: datetime) -> str:
    then = datetime.strptime(fetched_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    seconds = max(int((now - then).total_seconds()), 0)
    for size, unit, below in ((60, "minute", 3600), (3600, "hour", 172800), (86400, "day", None)):
        if seconds < 60:
            return "less than a minute ago"
        if below is None or seconds < below:
            count = seconds // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    raise AssertionError("unreachable")


def freshness_note(sources: list[dict[str, Any]]) -> str:
    now = datetime.now(UTC)
    parts = []
    for prefix, label in (("jira_", "Jira"), ("notion_", "Notion")):
        times = [s["fetched_at"] for s in sources if s["tool"].startswith(prefix) and s["fetched_at"]]
        if times:
            parts.append(f"{label} data from {_age(min(times), now)}.")
    if any(not s["tool"].startswith(("jira_", "notion_")) for s in sources):
        parts.append("Contract data is live.")
    return " ".join(parts)


def done(
    *,
    model: str,
    usage: dict[str, int],
    intents: list[str],
    sources: list[dict[str, Any]],
    refused: bool = False,
    advice_refused: bool = False,
    truncated: bool = False,
) -> dict[str, Any]:
    return {
        "event": "done",
        "model": model,
        "prompt_id": TASK,
        "prompt_version": PROMPT_VERSION,
        "usage": usage,
        "ai_generated": True,
        "advisory_scope": SCOPE,
        "intents": intents,
        "sources": sources,
        "freshness_note": freshness_note(sources),
        "refused": refused,
        "advice_refused": advice_refused,
        "truncated": truncated,
    }


def _result_block(result: dict[str, Any]) -> dict[str, str]:
    body = {key: result.get(key) for key in ("ok", "reason", "provider", "data")}
    header = f"startup: {result['startup_name']}\nfetched_at: {result.get('fetched_at') or 'none'}"
    return {"source": result["tool"], "content": f"{header}\n{json.dumps(body)}"}


def _frames(body: "AskRequest", ctx: RequestContext, gateway: Gateway, found: dict[str, Any]) -> Iterator[str]:
    """The gateway's SSE frames. When the prompt is over budget, history goes first, then the last results; what was
    dropped is taken out of `found` so it is reported as cut and never cited."""
    history = [
        {"source": f"history.{n}", "content": f"{item.role}: {item.content}"}
        for n, item in enumerate(body.history, start=1)
    ]
    results = list(found["results"])
    omitted = list(found["omitted"])
    while True:
        blocks = [{"source": "question", "content": body.question}, *history, *map(_result_block, results)]
        request = LLMRequest(
            task=TASK,
            prompt_id=TASK,
            prompt_version=PROMPT_VERSION,
            input={"advice_requested": found["advice"], "omitted": ", ".join(omitted)},
            data_blocks=[DataBlock(**block) for block in blocks],
            model_override=body.model_override,
        )
        try:
            frames = gateway.stream(request, ctx)
            found.update(results=results, omitted=omitted, truncated=bool(omitted))
            return frames
        except ApiError as exc:
            if exc.code != "token_budget_exceeded" or not (history or len(results) > 1):
                raise
            if history:
                history.pop(0)
            else:
                omitted = list(dict.fromkeys([results.pop()["startup_name"], *omitted]))


def answer(
    body: "AskRequest", ctx: RequestContext, gateway: Gateway, found: dict[str, Any]
) -> Iterator[dict[str, Any]]:
    """`token`* then `done`, or `error`, for the routing results `found`."""
    block = SourceBlock()
    written: list[str] = []
    final: dict[str, Any] | None = None

    def token(text: str) -> dict[str, Any]:
        written.append(text)
        return {"event": "token", "text": text}

    prefix = li11.LI11_REFUSAL + " " if found["advice"] else ""
    for frame in _frames(body, ctx, gateway, found):
        head, _, raw = frame.partition("\n")
        event, data = head.removeprefix("event: "), json.loads(raw.removeprefix("data: ").strip())
        if event == "error":
            yield {"event": "error", **data}
            return
        if event == "done":
            final = data
            continue
        text = block.feed(data["text"])
        if text:
            if prefix:
                yield token(prefix)
                prefix = ""
            yield token(text)
    if final is None:
        yield {"event": "error", "code": "ai_unavailable", "message": "The AI service failed."}
        return
    rest, listed = block.close()
    if prefix:
        yield token(prefix)
    if rest:
        yield token(rest)

    used = [r for r in found["results"] if r["ok"]]
    called = {r["tool"] for r in used}
    for name in listed:
        if name not in called:
            logger.warning(
                "assistant.unknown_source",
                request_id=ctx.request_id,
                tool=name if _TOOL_NAME.match(name) else "unreadable",
            )
    missing = dict.fromkeys(
        f"{r['startup_name']} has not connected {r['provider']}."
        for r in found["results"]
        if r.get("reason") == "not_connected"
    )
    model_text = "".join(written).removeprefix(li11.LI11_REFUSAL + " ")
    for sentence in missing:
        if sentence.lower() not in model_text.lower():
            yield token(f" {sentence}")
    known = [r.get("data") for r in found["results"]] + [r["startup_name"] for r in found["results"]]
    count = unsupported_figures(model_text, known)
    if count:
        logger.warning("assistant.unsupported_figure", request_id=ctx.request_id, count=count)
        yield token(f"\n\n{FIGURE_WARNING}")
    sources = [{key: r.get(key) for key in ("tool", "startup_id", "fetched_at", "ref")} for r in used]
    usage = {key: found["usage"][key] + final["usage"][key] for key in found["usage"]}
    yield done(
        model=final["model"],
        usage=usage,
        intents=found["intents"],
        sources=sources,
        advice_refused=found["advice"],
        truncated=found["truncated"],
    )
