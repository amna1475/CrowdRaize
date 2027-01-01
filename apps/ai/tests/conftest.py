import json
import os
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import service_jwt
from app.config import Settings
from app.main import create_app

K1 = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
K2 = "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8="
RID = "req-12345678"


def keys_json(**keys: str) -> str:
    return json.dumps(keys)


def make_settings(keys: dict[str, str] | None = None, active: str = "k1", budget: int = 8000) -> Settings:
    return Settings(
        service_jwt_keys=json.dumps(keys or {"k1": K1}),
        service_jwt_active_kid=active,
        ai_default_token_budget=budget,
        chroma_url="memory://",
    )


@pytest.fixture
def app() -> Iterator[FastAPI]:
    yield create_app(make_settings())


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def llm_body(**over: object) -> dict[str, object]:
    body: dict[str, object] = {
        "task": "platform_echo",
        "prompt_id": "platform_echo",
        "prompt_version": "v1",
        "input": {"topic": "test"},
    }
    body.update(over)
    return body


@pytest.fixture
def token(app: FastAPI) -> str:
    return service_jwt.mint("core", "ai", "9c1e0000-0000-4000-8000-000000000001", RID, task="demo")


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


@pytest.fixture(autouse=True)
def _reset_fake_llm() -> Iterator[None]:
    from app.providers.fake_llm import FakeLLM

    FakeLLM.reset()
    yield
    FakeLLM.reset()


@pytest.fixture(autouse=True)
def _pace_groq_live_requests(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt-in evaluation pacing only: retry real Groq 429s, never change production retry behavior."""
    if not request.node.get_closest_marker("live") or os.environ.get("GROQ_LIVE_RETRY_RATE_LIMITS") != "1":
        return
    original_send = httpx.Client.send

    def send(client: httpx.Client, req: httpx.Request, **kwargs: Any) -> httpx.Response:
        for attempt in range(4):
            response = original_send(client, req, **kwargs)
            if req.url.host != "api.groq.com" or response.status_code != 429 or attempt == 3:
                return response
            try:
                delay = float(response.headers.get("retry-after", "10"))
            except ValueError:
                return response
            if not 0 < delay <= 60:
                return response
            response.close()
            request.node.user_properties.append(("groq_rate_limit_wait_seconds", delay))
            time.sleep(delay + 0.1)
        raise AssertionError("unreachable")

    monkeypatch.setattr(httpx.Client, "send", send)


@pytest.fixture
def rag() -> Any:
    from tests.advs import Rag

    return Rag()
