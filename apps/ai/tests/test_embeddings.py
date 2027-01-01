"""ADVS-F01: the embedding provider slot (ADVS-T01..T07)."""

import math
import random
import string

import pytest

from app.errors import ApiError
from app.providers import embeddings, embeddings_real
from app.providers.embeddings import FakeEmbeddingProvider, get_embedder
from tests.advs import Rag, advs_settings, error_code


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_advs_t01_fake_vectors_are_deterministic() -> None:
    provider = FakeEmbeddingProvider(64)
    first = provider.embed(["monthly price per seat"])
    assert first == provider.embed(["monthly price per seat"])
    assert first == FakeEmbeddingProvider(64).embed(["monthly price per seat"])


def test_advs_t02_vectors_have_the_dimension_and_unit_length() -> None:
    rng = random.Random(2)  # noqa: S311 - test data
    texts = [
        " ".join("".join(rng.choices(string.ascii_letters, k=6)) for _ in range(rng.randint(1, 40))) for _ in range(20)
    ]
    for vector in FakeEmbeddingProvider(64).embed(texts):
        assert len(vector) == 64
        assert math.sqrt(cosine(vector, vector)) == pytest.approx(1.0, abs=1e-9)


def test_advs_t03_similar_texts_are_close_and_unrelated_ones_are_not() -> None:
    a, b, c = FakeEmbeddingProvider(1024).embed(
        ["monthly price per seat", "price per seat monthly", "annual rainfall in Peru"]
    )
    assert abs(cosine(a, c)) < 0.25
    assert cosine(a, b) > 0.5 + abs(cosine(a, c))


def test_advs_t04_text_without_words_has_one_fixed_vector() -> None:
    empty, symbols = FakeEmbeddingProvider(64).embed(["", "?! ..."])
    assert empty == symbols == FakeEmbeddingProvider(64).embed([""])[0]
    assert sorted(empty) == [0.0] * 63 + [1.0]


def test_advs_t05_batch_limits() -> None:
    provider = FakeEmbeddingProvider(64)
    assert provider.embed([]) == []
    assert len(provider.embed(["a"] * 128)) == 128
    with pytest.raises(ValueError):
        provider.embed(["a"] * 129)


def test_advs_t06_an_unknown_provider_is_a_503_that_points_to_the_open_decision() -> None:
    response = Rag_with_provider("openai-x").post("/v1/embeddings/embed", {"texts": ["a"]})
    assert response.status_code == 503
    assert error_code(response) == "provider_not_configured"
    with pytest.raises(ApiError) as stub:
        embeddings_real.unconfigured(1024)
    assert (stub.value.code, stub.value.status) == ("provider_not_configured", 503)
    assert "Q-1" in stub.value.message


def Rag_with_provider(name: str) -> Rag:  # noqa: N802 - reads like the class it builds
    rag = Rag()
    rag.app.state.settings.embedding_provider = name
    rag.app.state.settings.provider_embeddings = "real"
    return rag


def test_advs_t07_fake_mode_ignores_the_configured_provider() -> None:
    settings = advs_settings(embedding_provider="something")
    assert embeddings.adapter_name(settings) == "fake"
    assert isinstance(get_embedder(settings), FakeEmbeddingProvider)
