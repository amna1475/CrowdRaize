"""ADVS-F03: retrieval over the allowed collections (ADVS-T46..T49)."""

from typing import Any
from uuid import uuid4

import pytest
from structlog.testing import capture_logs

from app.providers.embeddings import FakeEmbeddingProvider
from app.rag.retrieval import Chunk, only_requested, retrieve
from app.vectorstore import KB_GLOBAL, Hit

A = f"startup_{uuid4()}"


class StubStore:
    def __init__(self, hits: dict[str, list[Hit]]) -> None:
        self.hits = hits

    def query(self, name: str, _vector: list[float], n_results: int) -> list[Hit]:
        return self.hits.get(name, [])[:n_results]


class RecordingEmbedder(FakeEmbeddingProvider):
    def __init__(self) -> None:
        super().__init__(64)
        self.texts: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.texts += texts
        return super().embed(texts)


def hit(ident: str, similarity: float, startup_id: str = "") -> Hit:
    return Hit(ident, f"text {ident}", {"startup_id": startup_id}, similarity)


def run(hits: dict[str, list[Hit]], collections: list[str], **kwargs: Any) -> list[Chunk]:
    store: Any = StubStore(hits)
    kwargs.setdefault("embedder", FakeEmbeddingProvider(64))
    return retrieve(kwargs.pop("question", "a question of five words"), collections, store=store, **kwargs)


def test_advs_t46_collections_are_merged_by_similarity() -> None:
    own = A.removeprefix("startup_")
    hits = {
        KB_GLOBAL: [hit("k1", 0.95), hit("k0", 0.8)],
        A: [hit("b", 0.9, own), hit("a", 0.8, own), hit("c", 0.8, own)],
    }
    assert [c.id for c in run(hits, [A, KB_GLOBAL], top_k=5)] == ["k1", "b", "a", "c", "k0"]
    assert [c.id for c in run(hits, [A, KB_GLOBAL], top_k=2)] == ["k1", "b"]


@pytest.mark.parametrize(
    ("question", "embedded"),
    [
        ("and the price?", "What do they sell? and the price?"),
        ("what is the monthly price", "what is the monthly price"),
    ],
)
def test_advs_t47_a_short_question_gets_the_previous_one(question: str, embedded: str) -> None:
    embedder = RecordingEmbedder()
    run({}, [A], question=question, embedder=embedder, history_hint="What do they sell?")
    assert embedder.texts == [embedded]


def test_advs_t48_a_chunk_of_another_startup_is_dropped_and_logged() -> None:
    own, foreign = A.removeprefix("startup_"), str(uuid4())
    with capture_logs() as logs:
        found = run({A: [hit("leak", 0.99, foreign), hit("ok", 0.6, own)]}, [A])
    assert [c.id for c in found] == ["ok"]
    assert [(line["event"], line["log_level"]) for line in logs] == [("rag.leak_blocked", "error")]
    with capture_logs() as logs:
        assert only_requested([Chunk("x", "secret", 0.9, {"startup_id": own}, f"startup_{foreign}")], [A]) == []
    assert logs[0]["event"] == "rag.leak_blocked" and "secret" not in str(logs)


def test_advs_t49_a_missing_collection_is_empty(rag: Any) -> None:
    embedder = FakeEmbeddingProvider(1024)
    assert retrieve("a question", [rag.collection], store=rag.store, embedder=embedder) == []
