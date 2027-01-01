"""ASST-F01: the AI side's client for Core's read-only assistant tools."""

import asyncio

import httpx
import pytest

from app import service_jwt
from app.graphs import assistant_tools as tools
from tests.conftest import make_settings

INVESTOR = "9c1e0000-0000-4000-8000-000000000001"
STARTUP = "7a000000-0000-4000-8000-000000000002"


def _client(handler) -> tools.ToolClient:  # type: ignore[no-untyped-def]
    settings = make_settings()
    service_jwt.configure(settings.service_jwt_keys, settings.service_jwt_active_kid)
    return tools.ToolClient(settings, INVESTOR, "req-12345678", transport=httpx.MockTransport(handler))


def test_asst_f01_call_is_a_get_signed_for_the_investor() -> None:
    seen: list[httpx.Request] = []

    def core(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"tool": "jira_search", "ok": True, "data": {}})

    result = asyncio.run(_client(core).call("jira_search", STARTUP, {"query": "login"}))
    assert result["ok"] is True
    request = seen[0]
    assert request.method == "GET" and request.url.path == "/internal/assistant/tools/jira_search"
    assert dict(request.url.params) == {"investor_id": INVESTOR, "startup_id": STARTUP, "query": "login"}
    claims = service_jwt.verify(request.headers["Authorization"].split()[1], "core", {"ai"})
    assert claims.sub == INVESTOR and claims.rid == "req-12345678"


def test_asst_f01_portfolio() -> None:
    body = {"startups": [{"id": STARTUP, "name": "Acme", "basis": "deal"}], "other_startup_names": ["Xenon"]}
    assert asyncio.run(_client(lambda r: httpx.Response(200, json=body)).portfolio()) == body


def test_asst_f01_403_not_in_portfolio_is_its_own_error() -> None:
    error = {"error": {"code": "not_in_portfolio", "message": "no"}}
    with pytest.raises(tools.NotInPortfolio):
        asyncio.run(_client(lambda r: httpx.Response(403, json=error)).call("jira_sprint", STARTUP, {}))


@pytest.mark.parametrize("status", [401, 403, 404, 500])
def test_asst_f01_any_other_failure_is_tool_unavailable(status: int) -> None:
    client = _client(lambda r: httpx.Response(status, json={"error": {"code": "forbidden"}}))
    with pytest.raises(tools.ToolUnavailable):
        asyncio.run(client.call("jira_sprint", STARTUP, {}))


def test_asst_f01_timeout_is_tool_unavailable() -> None:
    def core(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    assert tools.TIMEOUT_S == 12.0
    with pytest.raises(tools.ToolUnavailable):
        asyncio.run(_client(core).call("jira_sprint", STARTUP, {}))
