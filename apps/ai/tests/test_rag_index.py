"""ADVS-F02: POST /v1/rag/index and /v1/rag/delete (ADVS-T20..T26, the AI side of T38)."""

from typing import Any
from uuid import uuid4

import pytest

from tests.advs import Rag, error_code
from tests.test_chunking import text_of


def stored(rag: Rag, collection: str | None = None) -> Any:
    return rag.store.collection(collection or rag.collection).get(include=["metadatas", "documents"])


def test_advs_t20_chunk_metadata(rag: Rag) -> None:
    source_id = str(uuid4())
    response = rag.index(text=text_of(2500), source_id=source_id, source_version=3, title="Project context v3")
    assert response.status_code == 200
    assert response.json() == {"chunk_count": 4, "replaced_chunks": 0, "embedding_provider": "fake", "dim": 1024}
    metadatas = sorted(stored(rag)["metadatas"], key=lambda m: m["chunk_index"])
    assert metadatas == [
        {
            "startup_id": rag.startup_id,
            "source_type": "context",
            "source_key": "context",
            "source_id": source_id,
            "source_version": 3,
            "chunk_index": i,
            "title": "Project context v3",
        }
        for i in range(4)
    ]
    assert rag.store.count(rag.collection) == 4


def test_advs_t21_indexing_twice_changes_nothing(rag: Rag) -> None:
    body = rag.index_body(text=text_of(1700))
    first = rag.post("/v1/rag/index", body).json()
    before = stored(rag)
    second = rag.post("/v1/rag/index", body).json()
    assert first["chunk_count"] == second["chunk_count"] == rag.store.count(rag.collection) == 3
    assert sorted(before["ids"]) == sorted(stored(rag)["ids"])


def test_advs_t22_a_new_version_replaces_only_its_own_source(rag: Rag) -> None:
    rag.index(text=text_of(2500))
    rag.index(source_type="artifact", source_key="artifact:deck", text="The deck.")
    response = rag.index(source_version=2, text="Short now.")
    assert response.json()["replaced_chunks"] == 4
    kept = {(m["source_key"], m["source_version"]) for m in stored(rag)["metadatas"]}
    assert kept == {("context", 2), ("artifact:deck", 1)}
    assert rag.store.count(rag.collection) == 2


def test_advs_t22_a_shorter_text_of_the_same_version_leaves_no_tail(rag: Rag) -> None:
    rag.index(text=text_of(2500))
    rag.index(text="Short now.")
    assert stored(rag)["documents"] == ["Short now."]


def test_advs_t23_the_source_is_never_missing_while_it_is_replaced(rag: Rag, monkeypatch: Any) -> None:
    rag.index()
    counts: list[int] = []
    delete = rag.store.delete

    def spy(name: str, where: dict[str, Any]) -> int:
        counts.append(rag.store.count(name))
        removed = delete(name, where)
        counts.append(rag.store.count(name))
        return removed

    monkeypatch.setattr(rag.store, "delete", spy)
    assert rag.index(source_version=2, text="New text.").status_code == 200
    assert counts and min(counts) >= 1
    assert counts[0] == 2  # the new chunk was there before the old one went


def test_advs_t24_an_empty_new_version_removes_the_old_one(rag: Rag) -> None:
    rag.index()
    response = rag.index(source_version=2, text="")
    assert response.status_code == 200
    assert (response.json()["chunk_count"], response.json()["replaced_chunks"]) == (0, 1)
    assert rag.store.count(rag.collection) == 0


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"startup_id": str(uuid4())}, "validation_error"),
        ({"startup_id": None}, "validation_error"),
        ({"collection": "kb_global"}, "validation_error"),
        ({"title": "t" * 201}, "validation_error"),
        ({"text": "t" * 1_000_001}, "validation_error"),
        ({"collection": "kb_other"}, "collection_not_allowed"),
    ],
    ids=["other startup", "no startup", "kb with a startup", "title", "text", "unknown collection"],
)
def test_advs_t25_validation(rag: Rag, over: dict[str, Any], code: str) -> None:
    response = rag.index(**over)
    assert (response.status_code, error_code(response)) == (400, code)
    assert rag.store.exists(rag.collection) is False


def test_advs_t26_delete(rag: Rag) -> None:
    rag.index(text=text_of(2500))
    rag.index(source_type="artifact", source_key="artifact:deck", text="The deck.")

    def delete(**body: Any) -> Any:
        return rag.post("/v1/rag/delete", {"collection": rag.collection, **body})

    assert delete(source_key="context").json() == {"deleted_chunks": 4}
    assert delete(source_key="context").json() == {"deleted_chunks": 0}
    both = delete(source_key="context", drop_collection=True)
    assert (both.status_code, error_code(both)) == (400, "validation_error")
    assert delete(drop_collection=True).json() == {"deleted_chunks": 1}
    assert rag.store.exists(rag.collection) is False
    for body in ({"source_key": "context"}, {"drop_collection": True}):
        missing = delete(**body)
        assert (missing.status_code, missing.json()) == (200, {"deleted_chunks": 0})


def test_advs_t38_dropping_a_collection_repairs_a_dimension_change(rag: Rag) -> None:
    rag.index()
    wider = Rag(embedding_dim=128)
    body = rag.index_body()
    mismatch = wider.post("/v1/rag/index", body)
    assert (mismatch.status_code, error_code(mismatch)) == (409, "embedding_mismatch")
    dropped = wider.post("/v1/rag/delete", {"collection": rag.collection, "drop_collection": True})
    assert dropped.json() == {"deleted_chunks": 1}
    again = wider.post("/v1/rag/index", body)
    assert (again.status_code, again.json()["dim"]) == (200, 128)
