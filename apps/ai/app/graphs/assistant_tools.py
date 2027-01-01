"""Client for Core's read-only assistant tools (ASST-F01). The investor comes from the signed request, never from a
question or a model: the service token's `sub` and `investor_id` are always the same value."""

from typing import Any

import httpx

from app import service_jwt
from app.config import Settings

BASE = "/internal/assistant"
TIMEOUT_S = 12.0


class NotInPortfolio(Exception):
    """Core refused: the startup is not in the investor's portfolio."""


class ToolUnavailable(Exception):
    """Core did not answer the call."""


class ToolClient:
    def __init__(
        self,
        settings: Settings,
        investor_id: str,
        request_id: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = settings.core_url.rstrip("/") + BASE
        self._investor = investor_id
        self._request_id = request_id or "no-request"
        self._transport = transport

    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        token = service_jwt.mint("ai", "core", self._investor, self._request_id, None, 60)
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT_S, transport=self._transport) as http:
                response = await http.get(
                    self._base + path,
                    params={"investor_id": self._investor, **params},
                    headers={"Authorization": f"Bearer {token}"},
                )
            body = response.json()
        except (httpx.HTTPError, ValueError):
            raise ToolUnavailable from None
        if response.status_code == 200 and isinstance(body, dict):
            return body
        error = body.get("error") if isinstance(body, dict) else None
        if response.status_code == 403 and isinstance(error, dict) and error.get("code") == "not_in_portfolio":
            raise NotInPortfolio
        raise ToolUnavailable

    async def portfolio(self) -> dict[str, Any]:
        return await self._get("/portfolio", {})

    async def call(self, tool: str, startup_id: str, args: dict[str, str]) -> dict[str, Any]:
        return await self._get(f"/tools/{tool}", {"startup_id": startup_id, **args})
