"""Which tools answer which intent (ASST-F02), who is being asked about, and the advice check. All in code: the model
labels a question, and these tables decide what is read."""

import re
from typing import Any

from app.rag import li11

INTENT_TOOLS: dict[str, tuple[str, ...]] = {
    "sprint_progress": ("jira_sprint",),
    "velocity": ("jira_velocity",),
    "blockers": ("jira_velocity", "jira_search"),
    "milestone_status": ("contract_status", "notion_milestones"),
    "notion_notes": ("notion_pages", "notion_milestones"),
    "financials": ("pnl_reports", "ledger_statement"),
    "contract_status": ("contract_status",),
    "general": ("contract_status", "jira_sprint"),
}
MAX_CALLS = 8
DEFAULT_SEARCH = "block"
MIN_NAME_CHARS = 3
# What the shared LI-11 detector misses in an investor's wording ("Is Acme a good investment?").
MORE_ADVICE = re.compile(
    r"(good|bad|smart|safe|wise|sound) (investment|bet)"
    r"|i should (invest|put|buy|back|fund)"
    r"|(would it be|is it) .{0,30}\b(invest|buy|put)\b"
    r"|(good|right) time to (invest|buy|put)",
    re.IGNORECASE,
)


def is_advice(question: str, wants_advice: bool) -> bool:
    return wants_advice or li11.is_advice_request(question) or MORE_ADVICE.search(question) is not None


def mentions(text: str, name: str) -> list[tuple[int, int]]:
    """Where `name` appears in `text` as whole words, in any case."""
    return [m.span() for m in re.finditer(rf"(?<!\w){re.escape(name.strip())}(?!\w)", text, re.IGNORECASE)]


def names_outsider(question: str, others: list[str], own: list[str]) -> bool:
    """A startup outside the portfolio is named. A name that is only part of an owned one does not count."""
    spans = [span for name in own for span in mentions(question, name)]
    return any(
        not any(first <= start and end <= last for first, last in spans)
        for name in others
        if len(name.strip()) >= MIN_NAME_CHARS
        for start, end in mentions(question, name)
    )


def match_mentions(question: str, found: list[str], portfolio: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The portfolio startups the classifier's mentions point to (all of them when nothing was mentioned), or None
    when a mention matches none. A mention the question never contained is ignored."""
    wanted: set[str] = set()
    for mention in found:
        if not mention.strip() or not mentions(question, mention):
            continue
        matched = [s["id"] for s in portfolio if mentions(mention, s["name"]) or mentions(s["name"], mention)]
        if not matched:
            return None
        wanted.update(matched)
    return [s for s in portfolio if s["id"] in wanted] if wanted else list(portfolio)


def plan(
    intents: list[str], startups: list[dict[str, Any]], search_query: str | None
) -> tuple[list[tuple[str, dict[str, Any], dict[str, str]]], list[str]]:
    """(tool, startup, args) in map order, startup by startup, at most `MAX_CALLS`; and the names left out."""
    tools = list(dict.fromkeys(tool for intent in intents for tool in INTENT_TOOLS[intent]))
    query = (search_query or "").strip() or DEFAULT_SEARCH
    pairs = [
        (tool, startup, {"query": query} if tool == "jira_search" else {}) for startup in startups for tool in tools
    ]
    omitted = list(dict.fromkeys(startup["name"] for _, startup, _ in pairs[MAX_CALLS:]))
    return pairs[:MAX_CALLS], omitted
