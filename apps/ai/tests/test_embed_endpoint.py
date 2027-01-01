"""ADVS-F01: POST /v1/embeddings/embed and readiness (ADVS-T13, T14)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import service_jwt
from app.main import create_app
from tests.advs import USER, Rag, advs_settings, error_code
from tests.conftest import RID, bearer


def test_advs_t13_embed(rag: Rag) -> None:
    response = rag.post("/v1/embeddings/embed", {"texts": ["a", "b"]})
    assert response.status_code == 200
    body = response.json()
    assert (len(body["vectors"]), body["dim"], body["provider"]) == (2, 1024, "fake")
    assert {len(vector) for vector in body["vectors"]} == {1024}


@pytest.mark.parametrize("texts", [[], ["a"] * 65, [""], ["a" * 8001]], ids=["none", "65", "empty", "8001 chars"])
def test_advs_t13_embed_validation(rag: Rag, texts: list[str]) -> None:
    response = rag.post("/v1/embeddings/embed", {"texts": texts})
    assert (response.status_code, error_code(response)) == (400, "validation_error")


def test_advs_t13_embed_needs_a_token_for_this_service(rag: Rag) -> None:
    wrong = bearer(service_jwt.mint("core", "realtime", USER, RID))
    for headers in ({}, wrong):
        response = rag.client.post("/v1/embeddings/embed", json={"texts": ["a"]}, headers=headers)
        assert (response.status_code, error_code(response)) == (401, "unauthenticated")


@pytest.mark.parametrize(("alive", "status", "check"), [(True, 200, "ok"), (False, 503, "unavailable")])
def test_advs_t14_readiness_with_chroma(monkeypatch: Any, alive: bool, status: int, check: str) -> None:
    app = create_app(advs_settings(chroma_url="http://127.0.0.1:9"))
    if alive:
        monkeypatch.setattr(app.state.vectorstore, "heartbeat", lambda: True)
    response = TestClient(app).get("/health/ready")
    assert response.status_code == status
    assert response.json()["checks"]["chroma"] == check
    assert response.json()["checks"]["embeddings"] == "fake"


def test_advs_t14_readiness_skips_an_in_memory_store(rag: Rag) -> None:
    response = rag.client.get("/health/ready")
    assert response.status_code == 200
    assert "chroma" not in response.json()["checks"]
    assert response.json()["checks"]["embeddings"] == "fake"
