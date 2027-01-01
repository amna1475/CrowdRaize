"""ADVS-F01: the Chroma client (ADVS-T08..T12)."""

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from chromadb.errors import UniqueConstraintError

from app.errors import ApiError
from app.providers.embeddings import FakeEmbeddingProvider
from app.vectorstore import MEMORY_URL, VectorStore, validate_collection_name


class OtherProvider(FakeEmbeddingProvider):
    name = "other"


def make_store(dim: int = 64, provider: type[FakeEmbeddingProvider] = FakeEmbeddingProvider) -> VectorStore:
    return VectorStore(MEMORY_URL, lambda: provider(dim))


def axis(index: int, sign: float = 1.0, dim: int = 64) -> list[float]:
    return [sign if i == index else 0.0 for i in range(dim)]


def test_advs_t08_collection_names() -> None:
    startup = f"startup_{uuid4()}"
    assert validate_collection_name(startup) == startup
    assert validate_collection_name("kb_global") == "kb_global"
    for name in ("startup_x", "kb_other", startup.capitalize(), f"{startup}/..", f"{startup}\n", ""):
        with pytest.raises(ApiError) as error:
            validate_collection_name(name)
        assert (error.value.code, error.value.status) == ("collection_not_allowed", 400)


def test_advs_t09_cosine_becomes_a_similarity_between_0_and_1() -> None:
    store, name = make_store(), f"startup_{uuid4()}"
    vectors = {"same": axis(0), "orthogonal": axis(1), "opposite": axis(0, -1.0)}
    store.upsert(name, list(vectors), list(vectors), list(vectors.values()), [{"k": 1}] * 3)
    found = {hit.id: hit.similarity for hit in store.query(name, axis(0), 3)}
    assert found == pytest.approx({"same": 1.0, "orthogonal": 0.5, "opposite": 0.0}, abs=1e-6)


@pytest.mark.parametrize(
    ("dim", "provider", "current"),
    [
        (128, FakeEmbeddingProvider, {"provider": "fake", "dim": 128}),
        (64, OtherProvider, {"provider": "other", "dim": 64}),
    ],
)
def test_advs_t10_a_collection_of_another_embedder_is_refused(
    dim: int, provider: type[FakeEmbeddingProvider], current: dict[str, object]
) -> None:
    name = f"startup_{uuid4()}"
    make_store().collection(name)
    with pytest.raises(ApiError) as error:
        make_store(dim, provider).collection(name)
    assert (error.value.code, error.value.status) == ("embedding_mismatch", 409)
    assert error.value.details["stored"] == {"provider": "fake", "dim": 64}
    assert error.value.details["current"] == current


def test_advs_t11_missing_and_small_collections() -> None:
    store, name = make_store(), f"startup_{uuid4()}"
    assert store.query(name, axis(0), 5) == []
    assert store.exists(name) is False  # asking did not create it
    store.upsert(name, ["a", "b"], ["a", "b"], [axis(0), axis(1)], [{"k": 1}] * 2)
    assert len(store.query(name, axis(0), 50)) == 2


def test_advs_t12_unreachable_chroma() -> None:
    store = VectorStore("http://127.0.0.1:9", lambda: FakeEmbeddingProvider(64))
    with pytest.raises(ApiError) as error:
        store.query("kb_global", axis(0), 1)
    assert (error.value.code, error.value.status) == ("ai_unavailable", 503)
    assert error.value.message == "The knowledge store is temporarily unavailable."


@pytest.mark.parametrize("winner_dim", [64, 128])
def test_losing_the_race_to_create_a_collection(monkeypatch: pytest.MonkeyPatch, winner_dim: int) -> None:
    """Another request creates the collection between our look-up and our create: Chroma refuses ours."""
    store, winner, name = make_store(), make_store(winner_dim), f"startup_{uuid4()}"

    def refused(*_args: object, **_kwargs: object) -> None:
        winner.collection(name)
        raise UniqueConstraintError("already exists")

    assert winner.client is not store.client  # so the winner keeps the real method
    monkeypatch.setattr(store.client, "create_collection", refused)
    if winner_dim == 64:
        store.upsert(name, ["a"], ["text"], [axis(0)], [{"k": 1}])
        assert winner.count(name) == 1
    else:
        with pytest.raises(ApiError) as error:
            store.upsert(name, ["a"], ["text"], [axis(0)], [{"k": 1}])
        assert (error.value.code, error.value.status) == ("embedding_mismatch", 409)


def test_a_refused_create_without_a_collection_is_still_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    store = make_store()

    def refused(*_args: object, **_kwargs: object) -> None:
        raise UniqueConstraintError("already exists")

    monkeypatch.setattr(store.client, "create_collection", refused)
    with pytest.raises(ApiError) as error:
        store.collection(f"startup_{uuid4()}")
    assert (error.value.code, error.value.status) == ("ai_unavailable", 503)


def test_writes_of_one_service_take_turns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parallel first writes to a new collection can freeze Chroma 0.6, so the store never sends two at once."""
    store, name = make_store(), f"startup_{uuid4()}"
    running, most = 0, 0

    def slow(call: Any) -> Any:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            nonlocal running, most
            running += 1
            most = max(most, running)
            time.sleep(0.02)
            try:
                return call(*args, **kwargs)
            finally:
                running -= 1

        return wrapper

    collection = type(store.collection(f"startup_{uuid4()}"))
    monkeypatch.setattr(store.client, "create_collection", slow(store.client.create_collection))
    monkeypatch.setattr(collection, "upsert", slow(collection.upsert))
    monkeypatch.setattr(collection, "delete", slow(collection.delete))

    def write(index: int) -> None:
        store.upsert(name, [str(index)], ["text"], [axis(index)], [{"k": index}])
        store.delete(name, {"k": index + 100})
        store.upsert(name, [f"{index}-old"], ["text"], [axis(index)], [{"k": index + 100}])
        store.delete(name, {"k": index + 100})

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(write, range(5)))
    assert most == 1
    assert store.count(name) == 5
