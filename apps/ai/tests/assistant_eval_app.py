"""Test-only entry point for the ASST-F04 evaluation: the real app plus a route that scripts the fake model. It lives
in `tests/` and is never part of a deployment."""

from typing import Any

from fastapi import FastAPI

from app.errors import ApiError
from app.main import create_app as real_app
from app.providers.fake_llm import FakeLLM


def create_app() -> FastAPI:
    app = real_app()

    @app.post("/__script")
    def script(body: dict[str, Any]) -> dict[str, bool]:
        FakeLLM.reset()
        for task, response in body.items():
            if isinstance(response, dict) and "__error__" in response:
                response = ApiError(response["__error__"], "The AI service failed.", 503)
            FakeLLM.script(task, [response])
        return {"ok": True}

    return app
