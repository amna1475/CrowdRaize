# mypy: ignore-errors
"""ADVS-F03: `ai.call` and `ai.call_stream` (ADVS-T72, T73). T74 is the unchanged test_ai_gateway.py."""

from uuid import uuid4

import pytest
from django.utils import timezone

from crowdraise.accounts.models import Role, User
from crowdraise.platform import ai, ai_quota, providers
from crowdraise.platform.ai_budget import AiPaused
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers import ProviderError

PATH = "/v1/some/path"
DONE = {"event": "done", "model": "m", "usage": {"input_tokens": 7, "output_tokens": 5}}


@pytest.fixture(autouse=True)
def _hooks():
    saved = list(ai._pre_call), list(ai._post_call)
    ai.clear_hooks()
    yield
    ai._pre_call[:], ai._post_call[:] = saved


@pytest.fixture
def user():
    return User(id=uuid4(), email="u@example.com", role=Role.FOUNDER)


@pytest.fixture
def llm():
    return providers.get("llm")


def paused(_task, _user):
    raise AiPaused(timezone.now(), "essential_only")


def test_advs_t72_call(user, llm):
    seen = []
    ai.register_pre_call(lambda task, _user: {"model_override": f"small-{task}"})
    ai.register_post_call(lambda task, who, result: seen.append((task, who, result.usage)))
    llm.script(PATH, {"value": 1, "usage": {"input_tokens": 7, "output_tokens": 5}})
    payload = {"a": 1}
    assert ai.call("t", PATH, payload, user=user)["value"] == 1
    assert llm.calls == [
        ("post", {"path": PATH, "json": {"a": 1, "model_override": "small-t"}, "user_id": str(user.id), "task": "t"})
    ]
    assert payload == {"a": 1}
    assert ai_quota.usage(user.id)["used"] == 12
    assert seen == [("t", user, {"input_tokens": 7, "output_tokens": 5})]


def test_advs_t72_call_failures(user, llm, settings):
    llm.script(PATH, ProviderError("down"))
    with pytest.raises(DomainError) as error:
        ai.call("t", PATH, {}, user=user)
    assert (error.value.code, error.value.status) == ("ai_unavailable", 503)
    settings.AI_DAILY_TOKEN_QUOTA = 0
    llm.script(PATH, {"value": 1})
    llm.calls.clear()
    with pytest.raises(DomainError) as error:
        ai.call("t", PATH, {}, user=user)
    assert error.value.code == "ai_quota_exceeded" and llm.calls == []
    assert ai.call("t", PATH, {}, user=None) == {"value": 1}


def test_advs_t73_call_stream(user, llm):
    llm.script(PATH, [{"event": "token", "text": "a"}, DONE])
    events = ai.call_stream("t", PATH, {}, user=user)
    assert next(events)["event"] == "token"
    assert ai_quota.usage(user.id)["used"] == 0
    assert [e["event"] for e in events] == ["done"]
    assert ai_quota.usage(user.id)["used"] == 12


def test_advs_t73_errors_before_the_first_event(user, llm, settings):
    ai.register_pre_call(paused)
    with pytest.raises(AiPaused):
        ai.call_stream("t", PATH, {}, user=user)  # raised by the call itself
    ai.clear_hooks()
    llm.script(PATH, ProviderError("down"))
    with pytest.raises(DomainError) as error:
        next(ai.call_stream("t", PATH, {}, user=user))
    assert error.value.code == "ai_unavailable"
    settings.AI_DAILY_TOKEN_QUOTA = 0
    with pytest.raises(DomainError) as error:
        ai.call_stream("t", PATH, {}, user=user)
    assert error.value.code == "ai_quota_exceeded"


def test_advs_t73_a_broken_stream(user, monkeypatch, llm):
    def stream(self, path, json, **_):
        yield {"event": "token", "text": "a"}
        raise ProviderError("cut")

    from crowdraise.platform.ai_client import FakeAIClient

    monkeypatch.setattr(FakeAIClient, "stream", stream)
    events = ai.call_stream("t", PATH, {}, user=user)
    assert next(events)["text"] == "a"
    with pytest.raises(DomainError) as error:
        next(events)
    assert error.value.code == "ai_unavailable"
    assert ai_quota.usage(user.id)["used"] == 0
