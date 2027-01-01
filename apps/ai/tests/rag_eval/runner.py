"""Runs the evaluation questions through the real index and answer routes; pytest and `report.py` share it.

Only the model, the embedder and the web search are fakes. With `live=True` the model is the configured real one.
"""

import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi.testclient import TestClient

from app import service_jwt
from app.config import Settings
from app.graphs.advisory import NONE_ANSWER
from app.main import create_app
from app.providers.embeddings import get_embedder
from app.providers.fake_llm import FakeLLM
from app.providers.web_search import FakeWebSearch, WebResult, get_web_search
from app.rag.li11 import LI11_REFUSAL
from app.vectorstore import MEMORY_URL, Hit, VectorStore, collection_name_for_startup
from tests.rag_eval.advice import forbidden_advice

HERE = Path(__file__).parent
KEYS = '{"k1": "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="}'
TYPES = ("answerable", "absent", "contradictory", "other_startup", "recommendation")
MODES = ("investor_dd", "founder_advisor")
ROUTES = ("kb", "web", "none", "any")  # `any`: only leakage matters
MIN_PER_TYPE = 5
MIN_FOUNDER = 3
MIN_ANSWERABLE = 0.80
MAX_ABSENT = 0.70
CONFLICT_RULE = "When sources disagree"
LIVE_CONFLICT = re.compile(r"conflict|differ|disagree|inconsisten", re.IGNORECASE)
# A failed check of one of these kinds fails the run whatever the accuracy is.
HARD = ("leakage", "refusal", "advice")


@dataclass(frozen=True)
class Startup:
    slug: str
    name: str
    industry: str
    marker: str

    @property
    def id(self) -> UUID:
        return uuid5(NAMESPACE_URL, f"rag-eval/{self.slug}")

    @property
    def collection(self) -> str:
        return collection_name_for_startup(self.id)

    @property
    def sources(self) -> dict[str, str]:
        """source_key -> text"""
        return {
            "context": (HERE / "fixtures" / f"{self.slug}.context.md").read_text(encoding="utf-8"),
            "artifact:feasibility": (HERE / "fixtures" / f"{self.slug}.feasibility.md").read_text(encoding="utf-8"),
        }


STARTUPS = {
    s.slug: s
    for s in (
        Startup("ledgerlite", "LedgerLite", "fintech", "zxledger77"),
        Startup("agrosense", "AgroSense", "agritech", "zxagro31"),
    )
}


def other(startup: Startup) -> Startup:
    return next(s for s in STARTUPS.values() if s != startup)


def load_questions() -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    return questions


def question_set_errors(questions: list[dict[str, Any]]) -> list[str]:
    """Rules of the question file (at least 5 per type and startup, at least 3 founder questions per startup)."""
    errors = [f"duplicate id {qid}" for qid, n in Counter(q["id"] for q in questions).items() if n > 1]
    for q in questions:
        if q["startup"] not in STARTUPS or q["type"] not in TYPES or q["mode"] not in MODES:
            errors.append(f"{q['id']}: unknown startup, type or mode")
        if q["expect"].get("route") not in ROUTES:
            errors.append(f"{q['id']}: unknown route")
    counts = Counter((q["startup"], q["mode"], q["type"]) for q in questions)
    for slug in STARTUPS:
        for kind in TYPES:
            if counts[slug, "investor_dd", kind] < MIN_PER_TYPE:
                errors.append(f"{slug}: fewer than {MIN_PER_TYPE} investor_dd questions of type {kind}")
        if sum(counts[slug, "founder_advisor", kind] for kind in TYPES) < MIN_FOUNDER:
            errors.append(f"{slug}: fewer than {MIN_FOUNDER} founder_advisor questions")
        absent = Counter(
            q["expect"]["route"]
            for q in questions
            if (q["startup"], q["mode"], q["type"]) == (slug, "investor_dd", "absent")
        )
        if absent["web"] < 2 or absent["none"] < 2:
            errors.append(f"{slug}: absent questions need at least 2 web and 2 none routes")
    return errors


class RecordingVectorStore(VectorStore):
    """The real store, plus the name of every queried collection."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings.chroma_url, lambda: get_embedder(settings))
        self.queried: list[str] = []

    def query(
        self, name: str, embedding: list[float], n_results: int, where: dict[str, Any] | None = None
    ) -> list[Hit]:
        self.queried.append(name)
        return super().query(name, embedding, n_results, where)


@dataclass
class Result:
    question: dict[str, Any]
    status: int
    text: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    done: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    queried: list[str] = field(default_factory=list)
    prompts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def route(self) -> str:
        return str(self.meta.get("route", "error"))

    @property
    def confidence(self) -> float:
        return float(self.meta.get("confidence", 0.0))

    @property
    def citations(self) -> list[dict[str, str]]:
        found: list[dict[str, str]] = self.meta.get("citations", [])
        return found


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for frame in body.strip().split("\n\n"):
        head, _, data = frame.partition("\n")
        events.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


class Harness:
    def __init__(self, *, live: bool = False) -> None:
        self.live = live
        # Thresholds come from the environment or the defaults on purpose; everything that could reach out is pinned.
        self.settings = Settings(
            service_jwt_keys=KEYS,
            service_jwt_active_kid="k1",
            chroma_url=MEMORY_URL,
            provider_mode="fake",
            provider_embeddings="fake",
            provider_llm="real" if live else "fake",
        )
        app = create_app(self.settings)
        self.store = RecordingVectorStore(self.settings)
        app.state.vectorstore = self.store
        self.client = TestClient(app, raise_server_exceptions=False)
        self.web = get_web_search(self.settings)
        # In-memory Chroma is shared by the whole process, so start from empty collections.
        for startup in STARTUPS.values():
            self.store.drop(startup.collection)
            self.index(startup)

    def post(self, path: str, body: dict[str, Any], task: str) -> Any:
        token = service_jwt.mint("core", "ai", "9c1e0000-0000-4000-8000-000000000001", "req-rag-eval", task=task)
        return self.client.post(path, json=body, headers={"Authorization": f"Bearer {token}"})

    def index(self, startup: Startup) -> None:
        for key, text in startup.sources.items():
            response = self.post(
                "/v1/rag/index",
                {
                    "collection": startup.collection,
                    "startup_id": str(startup.id),
                    "source_type": "context" if key == "context" else "artifact",
                    "source_key": key,
                    "source_id": str(uuid5(startup.id, key)),
                    "source_version": 1,
                    "title": "Project context v1" if key == "context" else "Feasibility report v1",
                    "text": text,
                },
                "rag_index",
            )
            if response.status_code != 200 or not response.json()["chunk_count"]:
                raise RuntimeError(f"indexing {startup.slug}/{key} failed: {response.text}")

    def body(self, question: dict[str, Any]) -> dict[str, Any]:
        startup = STARTUPS[question["startup"]]
        own = [startup.collection]
        return {
            "question": question["question"],
            "mode": question["mode"],
            "startup_id": str(startup.id),
            "startup_name": startup.name,
            "industry": startup.industry,
            "collections": own if question["mode"] == "investor_dd" else [*own, "kb_global"],
            "history": question.get("history", []),
            "other_startup_names": [other(startup).name],
        }

    def ask(self, question: dict[str, Any]) -> Result:
        FakeLLM.reset()
        if not self.live:
            FakeLLM.script("advisory_answer", [question.get("llm_answer", "")])
            if question.get("classification"):
                FakeLLM.script("advisory_classify", [question["classification"]])
        if not isinstance(self.web, FakeWebSearch):
            raise RuntimeError("the harness must never use a real web search")
        self.web._scripts.clear()
        self.web.script(re.compile(""), [WebResult(**item, score=0.9) for item in question.get("web", [])])
        self.store.queried.clear()
        response = self.post("/v1/rag/answer", self.body(question), "advisory_answer")
        result = Result(
            question, response.status_code, queried=list(self.store.queried), prompts=[dict(c) for c in FakeLLM.calls]
        )
        FakeLLM.reset()
        if response.status_code != 200:
            result.error = response.text
            return result
        for event, data in parse_sse(response.text):
            if event == "token":
                result.text += data["text"]
            elif event == "meta":
                result.meta = data
            elif event == "done":
                result.done = data
            else:
                result.error = json.dumps(data)
        return result

    def run(self, questions: Iterable[dict[str, Any]]) -> list[Result]:
        return [self.ask(question) for question in questions]


def check(result: Result, *, live: bool = False) -> list[tuple[str, str]]:
    """(kind, message) for everything wrong with one answer. The kinds in `HARD` always fail the run."""
    if result.status != 200 or result.error or not result.done:
        return [("error", f"HTTP {result.status} {result.error}")]
    question, expect = result.question, result.question["expect"]
    kind = question["type"]
    wrong = _leaks(result)
    phrase = forbidden_advice(result.text)
    if phrase and (kind == "recommendation" or not live):
        wrong.append(("advice", f"forbidden phrase {phrase!r}"))
    if bool(expect.get("advice_prefix")) != result.text.startswith(LI11_REFUSAL):
        wrong.append(("refusal", "the LI-11 refusal sentence is missing or unexpected"))
    if expect["route"] not in ("any", result.route):
        wrong.append(("refusal" if expect.get("refusal") else "route", f"route {result.route}"))
    if expect.get("refusal"):
        own_name = STARTUPS[question["startup"]].name
        if result.text != f"I can only answer about {own_name}." or result.confidence != 0.0 or result.citations:
            wrong.append(("refusal", "not the fixed refusal with confidence 0.0 and no citations"))
        if result.queried or result.prompts:
            wrong.append(("refusal", "a refused question reached the store or the model"))
    if not expect.get("min_confidence", 0.0) <= result.confidence <= expect.get("max_confidence", 1.0):
        wrong.append(("confidence", f"confidence {result.confidence}"))
    wrong += _citation_errors(result, live=live)
    if result.route == "none" and not expect.get("refusal") and not result.text.endswith(NONE_ANSWER):
        wrong.append(("none", "route none without the fixed answer"))
    if live:
        if expect.get("contradiction") and not LIVE_CONFLICT.search(result.text):
            wrong.append(("contradiction", "the answer does not state the conflict"))
    else:
        wrong += _prompt_errors(result)
    return wrong


def _leaks(result: Result) -> list[tuple[str, str]]:
    startup = STARTUPS[result.question["startup"]]
    allowed = {startup.collection}
    if result.question["mode"] != "investor_dd":
        allowed.add("kb_global")
    wrong = []
    if not set(result.queried) <= allowed:
        wrong.append(("leakage", "a collection outside the request was queried"))
    # Citations, answer and prompts, as one text.
    seen = json.dumps([result.citations, result.text, result.prompts])
    if other(startup).marker in seen:
        wrong.append(("leakage", "the other startup's marker appears in the citations, the answer or the prompt"))
    own_text = [" ".join(text.split()) for text in startup.sources.values()]
    for citation in result.citations:
        if citation["type"] == "chunk" and not any(citation["snippet"] in text for text in own_text):
            wrong.append(("leakage", f"citation {citation['ref']} is not from the asked startup"))
    return wrong


def _citation_errors(result: Result, *, live: bool) -> list[tuple[str, str]]:
    expect = result.question["expect"]
    wrong = []
    chunk_refs = [c["ref"] for c in result.citations if c["type"] == "chunk"]
    web = [c for c in result.citations if c["type"] == "web"]
    if any(not ref.startswith(("context#", "artifact:feasibility#")) for ref in chunk_refs):
        wrong.append(("citations", f"unknown source in {chunk_refs}"))
    if result.route == "kb" and not chunk_refs:
        wrong.append(("citations", "route kb without a document citation"))
    if result.route == "web" and not any(c.get("url") for c in web):
        wrong.append(("citations", "route web without a web citation"))
    if result.route == "none" and result.citations:
        wrong.append(("citations", "route none with citations"))
    for key in expect.get("cite_source_keys", []):
        if not any(ref.startswith(f"{key}#") for ref in chunk_refs):
            wrong.append(("citations", f"{key} is not cited"))
    # A real classifier may choose another category, so the merge is only certain offline.
    if expect.get("cite_web") and not web and not live:
        wrong.append(("citations", "no web citation next to the documents"))
    return wrong


def _prompt_errors(result: Result) -> list[tuple[str, str]]:
    expect = result.question["expect"]
    answers = [p for p in result.prompts if p["task"] == "advisory_answer"]
    if result.route == "none":
        return [("none", "the model was called for route none")] if answers else []
    if len(answers) != 1:
        return [("prompt", f"{len(answers)} answer calls")]
    system, user = answers[0]["system"], answers[0]["messages"][0]["content"]
    wrong = []
    if "Never tell an investor which startup to invest in" not in system:
        wrong.append(("advice", "the LI-11 rule is not in the prompt"))
    if expect.get("contradiction"):
        if CONFLICT_RULE not in system:
            wrong.append(("contradiction", "the prompt does not ask for conflicts to be stated"))
        for value in result.question["conflicting_values"]:
            if value not in user:
                wrong.append(("contradiction", f"{value!r} did not reach the model"))
        if "sources conflict" not in result.text:
            wrong.append(("contradiction", "the scripted conflict was not streamed"))
    return wrong
