"""Shared setup of the ADVS tests: the real app on in-memory Chroma, with exact control over similarities."""

import math
import re
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from app import service_jwt
from app.config import Settings
from app.main import create_app
from app.providers.embeddings import get_embedder
from app.providers.fake_llm import FakeLLM
from app.providers.web_search import FakeWebSearch, WebResult, get_web_search
from app.vectorstore import KB_GLOBAL, MEMORY_URL
from tests.conftest import K1, RID, bearer, keys_json
from tests.rag_eval.runner import RecordingVectorStore, parse_sse

QUESTION = "What does the product cost per month for a team?"
USER = "9c1e0000-0000-4000-8000-000000000001"
WEB = [
    WebResult("Pricing survey", "https://example.com/survey", "Tools cost 20 to 60 dollars.", 0.9),
    WebResult("Market note", "https://example.org/note", "Prices rose last year.", 0.8),
]


def advs_settings(**over: Any) -> Settings:
    values: dict[str, Any] = {
        "service_jwt_keys": keys_json(k1=K1),
        "service_jwt_active_kid": "k1",
        "chroma_url": MEMORY_URL,
        "provider_mode": "fake",
    }
    return Settings(**{**values, **over})


def at_similarity(base: list[float], similarity: float, axis: int) -> list[float]:
    """A unit vector whose (cos + 1) / 2 with `base` is `similarity`; `axis` keeps several of them apart."""
    cosine = 2 * similarity - 1
    other = [-base[axis] * value for value in base]
    other[axis] += 1.0
    norm = math.sqrt(sum(value * value for value in other))
    sine = math.sqrt(max(0.0, 1 - cosine * cosine))
    return [cosine * b + sine * o / norm for b, o in zip(base, other, strict=True)]


class Answer:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.events = parse_sse(response.text)
        self.names = [name for name, _ in self.events]
        self.text = "".join(data["text"] for name, data in self.events if name == "token")
        self.meta: dict[str, Any] = next((d for n, d in self.events if n == "meta"), {})
        self.done: dict[str, Any] = next((d for n, d in self.events if n == "done"), {})


class Rag:
    """One startup in an otherwise empty store."""

    def __init__(self, **settings: Any) -> None:
        self.settings = advs_settings(**settings)
        self.app = create_app(self.settings)
        self.store = RecordingVectorStore(self.settings)
        self.app.state.vectorstore = self.store
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.startup_id = str(uuid4())
        self.collection = f"startup_{self.startup_id}"
        self.store.drop(KB_GLOBAL)  # in-memory Chroma is shared by the whole process
        web = get_web_search(self.settings)
        assert isinstance(web, FakeWebSearch)
        web._scripts.clear()
        web.calls.clear()
        self.web = web

    def post(self, path: str, body: dict[str, Any]) -> Any:
        return self.client.post(path, json=body, headers=bearer(service_jwt.mint("core", "ai", USER, RID)))

    def index_body(self, **over: Any) -> dict[str, Any]:
        body = {
            "collection": self.collection,
            "startup_id": self.startup_id,
            "source_type": "context",
            "source_key": "context",
            "source_id": str(uuid4()),
            "source_version": 1,
            "title": "Project context v1",
            "text": "Acme sells invoicing software for 40 dollars a month.",
        }
        return {**body, **over}

    def index(self, **over: Any) -> Any:
        return self.post("/v1/rag/index", self.index_body(**over))

    def seed(self, *chunks: tuple[str, float], question: str = QUESTION, collection: str | None = None) -> None:
        """Store texts at exact similarities to `question`."""
        name = collection or self.collection
        kb = name == KB_GLOBAL
        base = get_embedder(self.settings).embed([question])[0]
        self.store.upsert(
            name,
            [f"{name}-{i}" for i in range(len(chunks))],
            [text for text, _ in chunks],
            [at_similarity(base, similarity, i) for i, (_, similarity) in enumerate(chunks)],
            [
                {
                    "startup_id": "" if kb else name.removeprefix("startup_"),
                    "source_type": "kb_doc" if kb else "context",
                    "source_key": "kb_doc:pricing-guide" if kb else "context",
                    "source_id": str(uuid4()),
                    "source_version": 1,
                    "chunk_index": i,
                    "title": "Pricing guide" if kb else "Project context v1",
                }
                for i in range(len(chunks))
            ],
        )

    def script_web(self, results: list[WebResult] | None = None) -> None:
        self.web.script(re.compile(""), WEB if results is None else results)

    def body(self, **over: Any) -> dict[str, Any]:
        mode = over.get("mode", "investor_dd")
        body = {
            "question": QUESTION,
            "mode": mode,
            "startup_id": self.startup_id,
            "startup_name": "Acme",
            "industry": "fintech",
            "collections": [self.collection] if mode == "investor_dd" else [self.collection, KB_GLOBAL],
        }
        return {**body, **over}

    def raw(self, **over: Any) -> Any:
        return self.post("/v1/rag/answer", self.body(**over))

    def ask(self, **over: Any) -> Answer:
        response = self.raw(**over)
        assert response.status_code == 200, response.text
        return Answer(response)


def answer_calls() -> list[dict[str, Any]]:
    return [call for call in FakeLLM.calls if call["task"] == "advisory_answer"]


def user_prompt() -> str:
    calls = answer_calls()
    assert len(calls) == 1
    return str(calls[0]["messages"][0]["content"])


def error_code(response: Any) -> str:
    return str(response.json()["error"]["code"])
