"""ADVS-F03: web search (ADVS-T50..T53)."""

import json
import re
from collections.abc import Callable
from typing import Any

import httpx
import pybreaker
import pytest
from structlog.testing import capture_logs

from app.errors import ApiError
from app.providers.web_search import TAVILY_URL, FakeWebSearch, TavilyWebSearch, WebResult, get_web_search
from app.rag import web
from tests.advs import advs_settings

QUERY = "confidential words of the question"


def tavily(handler: Callable[[httpx.Request], httpx.Response]) -> TavilyWebSearch:
    return TavilyWebSearch("key-1", transport=httpx.MockTransport(handler))


def times_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow", request=request)


@pytest.mark.parametrize(
    "handler",
    [
        lambda _: httpx.Response(500),
        times_out,
        lambda _: httpx.Response(200, text="not json"),
        lambda _: httpx.Response(200, json=["a list"]),
        lambda _: httpx.Response(200, json={"results": ["not an object"]}),
        lambda _: httpx.Response(200, json={"results": None}),
    ],
    ids=["raises", "times out", "not json", "list", "bad item", "null results"],
)
def test_advs_t50_a_failed_search_is_no_results(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    monkeypatch.setattr(web, "get_web_search", lambda _settings: tavily(handler))
    with capture_logs() as logs:
        assert web.search(QUERY, settings=advs_settings()) == []
    assert [(line["event"], line["log_level"]) for line in logs] == [("rag.web_failed", "warning")]
    assert QUERY not in str(logs)


def test_advs_t51_tavily_request_and_cleaning() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        items = [
            {"title": "T" * 300, "url": "https://a.example", "content": "c" * 2000, "score": 0.7},
            {"title": "again", "url": "https://a.example", "content": "dup"},
            {"title": "ftp", "url": "ftp://a.example", "content": "x"},
            {"title": "js", "url": "javascript:alert(1)", "content": "x"},
            {"url": "http://b.example"},
        ]
        return httpx.Response(200, json={"results": items})

    provider = tavily(handler)
    results = provider.search("q" * 500, 5)
    request = requests[0]
    assert (request.method, str(request.url)) == ("POST", TAVILY_URL)
    assert request.headers["Authorization"] == "Bearer key-1"
    assert json.loads(request.content) == {
        "query": "q" * 400,
        "max_results": 5,
        "search_depth": "basic",
        "include_answer": False,
    }
    assert [r.url for r in results] == ["https://a.example", "http://b.example"]
    assert (len(results[0].title), len(results[0].content)) == (200, 1500)
    assert provider._http.timeout == httpx.Timeout(10.0)


def test_advs_t51_the_breaker_opens_after_five_failures() -> None:
    calls: list[int] = []

    def handler(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503)

    provider = tavily(handler)
    for _ in range(5):
        with pytest.raises((httpx.HTTPStatusError, pybreaker.CircuitBreakerError)):
            provider.search("q", 5)
    with pytest.raises(pybreaker.CircuitBreakerError):
        provider.search("q", 5)
    assert len(calls) == 5


def test_advs_t52_real_mode_without_a_key() -> None:
    settings = advs_settings(provider_mode="real", web_search_provider="tavily", tavily_api_key="")
    with pytest.raises(ApiError) as error:
        get_web_search(settings)
    assert (error.value.code, error.value.status) == ("provider_not_configured", 503)
    assert web.search(QUERY, settings=settings) == []


def test_advs_t53_scripted_fake() -> None:
    one, two = WebResult("1", "https://1.example", "", 1.0), WebResult("2", "https://2.example", "", 1.0)
    fake = FakeWebSearch()
    fake.script("market size", [one])
    fake.script(re.compile(r"market|price"), [two])
    assert fake.search("market size 2026", 5) == [one]
    assert fake.search("price list", 5) == [two]
    assert fake.search("rainfall", 5) == []
    assert fake.calls == [("market size 2026", 5), ("price list", 5), ("rainfall", 5)]
