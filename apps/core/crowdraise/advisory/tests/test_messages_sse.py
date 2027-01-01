# mypy: ignore-errors
"""ADVS-F04: asking a question (ADVS-T88..T97, T99..T101)."""

from unittest import mock

import pytest
from django.core.cache import cache
from django.utils import timezone

from crowdraise.advisory import services, views
from crowdraise.advisory.models import AdvisoryMessage, AdvisorySession
from crowdraise.advisory.tests.helpers import (
    SCOPE,
    SESSIONS,
    answer_events,
    client_for,
    investor,
    is_error,
    new_session,
    send,
    sse,
)
from crowdraise.audit.models import AuditLog
from crowdraise.matching.tests.factories import make_startup
from crowdraise.platform import ai, ai_quota
from crowdraise.platform.ai_budget import AiPaused
from crowdraise.platform.ai_client import FakeAIClient
from crowdraise.platform.providers import ProviderError

pytestmark = pytest.mark.django_db
PATH = "/v1/rag/answer"
CITATIONS = [{"type": "chunk", "ref": "context#0", "title": "Project context v1", "snippet": "It costs 40."}]


@pytest.fixture
def user():
    return investor()


@pytest.fixture
def session(user):
    return new_session(user, make_startup())


def nothing_happened(user, session):
    """No message is stored and the session can be used at once."""
    row = AdvisorySession.objects.get(pk=session)
    assert not row.messages.exists() and row.last_message_at is None and row.title == "New conversation"
    assert cache.get(f"advisory:lock:{session}") is None


@pytest.mark.parametrize("body", [{"content": ""}, {"content": " \n "}, {"content": "q" * 2001}, {}])
def test_advs_t88_validation(user, session, body):
    is_error(client_for(user).post(f"{SESSIONS}/{session}/messages", body, format="json"), 400, "validation_error")
    nothing_happened(user, session)


def test_advs_t89_the_stream(user, session):
    response = send(user, session)
    assert response["Content-Type"] == "text/event-stream; charset=utf-8"
    assert response["Cache-Control"] == "no-cache, no-transform"
    assert response["X-Accel-Buffering"] == "no"
    assert [name for name, _ in sse(response)] == ["token", "meta", "done"]


def test_advs_t90_done_and_storage(user, session, fake_ai):
    fake_ai.script(PATH, answer_events("It costs ", "40.", confidence=0.87, citations=CITATIONS))
    events = sse(send(user, session, "What does it cost?"))
    question, answer = AdvisoryMessage.objects.filter(session=session).order_by("created_at")
    assert events[-1] == (
        "done",
        {
            "message_id": str(answer.pk),
            "session_id": session,
            "title": "What does it cost?",
            "route": "kb",
            "confidence": 0.87,
            "ai_generated": True,
            "advisory_scope": SCOPE,
            "ai_model": "model-1",
            "ai_prompt_version": "advisory_answer@v1",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        },
    )
    assert (question.role, question.content, question.route) == ("user", "What does it cost?", None)
    assert (answer.role, answer.content, answer.route) == ("assistant", "It costs 40.", "kb")
    assert (str(answer.confidence), answer.citations) == ("0.870", CITATIONS)
    assert (answer.ai_model, answer.ai_prompt_version) == ("model-1", "advisory_answer@v1")
    assert AdvisorySession.objects.get(pk=session).last_message_at is not None


def test_advs_t91_title(user, session):
    question = "How  " + "many customers " * 5
    assert len(question) == 80
    expected = " ".join(question.split())[:60] + "…"
    assert sse(send(user, session, question))[-1][1]["title"] == expected
    assert sse(send(user, session, "Another one"))[-1][1]["title"] == expected
    other = new_session(user, make_startup())
    assert sse(send(user, other, "Short question"))[-1][1]["title"] == "Short question"


def test_advs_t92_history(user, session, fake_ai):
    for number in range(11):
        fake_ai.script(PATH, answer_events(f"answer {number}"))
        sse(send(user, session, f"question {number}"))
    assert fake_ai.calls[0][1]["json"]["history"] == []
    sse(send(user, session, "last"))
    assert fake_ai.calls[-1][1]["json"]["history"] == [
        {"role": role, "content": f"{word} {number}"}
        for number in range(6, 11)
        for role, word in (("user", "question"), ("assistant", "answer"))
    ]


def test_advs_t93_ai_unavailable(user, session, fake_ai):
    fake_ai.script(PATH, ProviderError("down"))
    response = send(user, session)
    is_error(response, 503, "ai_unavailable")
    assert response["Content-Type"] == "application/json"
    nothing_happened(user, session)


def test_advs_t94_paused_quota_and_rate(user, session, settings, fake_ai):
    until = timezone.now()

    def paused(_task, _user):
        raise AiPaused(until, "essential_only")

    ai.register_pre_call(paused)
    response = send(user, session)
    is_error(response, 503, "ai_paused")
    assert response.json()["error"]["details"]["until"] == until.strftime("%Y-%m-%dT%H:%M:%SZ")
    nothing_happened(user, session)
    ai.clear_hooks()

    ai_quota.charge(user.pk, 10)
    settings.AI_DAILY_TOKEN_QUOTA = 10
    is_error(send(user, session), 429, "ai_quota_exceeded")
    nothing_happened(user, session)
    assert fake_ai.calls == []


def test_advs_t94_the_31st_message_in_a_minute(user, session, settings):
    settings.THROTTLE_AI_USER = "30/min"
    for _ in range(30):
        assert send(user, session, "").status_code == 400  # refused, but counted
    is_error(send(user, session), 429, "rate_limited")
    nothing_happened(user, session)


def test_advs_t95_error_after_the_stream_started(user, session, fake_ai):
    fake_ai.script(PATH, [{"event": "token", "text": "It"}, {"event": "error", "code": "x", "message": "secret"}])
    events = sse(send(user, session))
    assert [name for name, _ in events] == ["token", "error"]
    assert events[1][1]["code"] == "ai_unavailable" and "secret" not in str(events)
    nothing_happened(user, session)


def test_advs_t95_a_stream_that_ends_too_early(user, session, fake_ai):
    fake_ai.script(PATH, [{"event": "token", "text": "It"}])
    assert [name for name, _ in sse(send(user, session))] == ["token", "error"]
    nothing_happened(user, session)


@pytest.mark.parametrize("read", [0, 1])
def test_advs_t96_the_client_goes_away(user, session, monkeypatch, read):
    closed = []

    def stream(self, path, json, **_):
        try:
            yield from answer_events("It ", "costs ", "40.")
        finally:
            closed.append(True)

    monkeypatch.setattr(FakeAIClient, "stream", stream)
    # What Django iterates, and closes when the client disconnects.
    body = views._Frames(services.send_message(user, session, "What does it cost?"))
    frames = iter(body)
    for _ in range(read):
        assert "event: token" in next(frames)
    assert closed == []
    body.close()
    assert closed == [True]
    nothing_happened(user, session)


def test_advs_t97_one_message_at_a_time(user, session):
    with mock.patch.object(services.cache, "add", wraps=cache.add) as add:
        first = send(user, session, "first")
    add.assert_called_once_with(f"advisory:lock:{session}", "1", 120)  # frees itself if the worker dies
    is_error(send(user, session, "second"), 409, "message_in_progress")
    sse(first)
    sse(send(user, session, "third"))
    questions = AdvisoryMessage.objects.filter(session=session, role="user").order_by("created_at")
    assert [m.content for m in questions] == ["first", "third"]


def test_advs_t99_information_only_labels(user, session, settings):
    events = dict(sse(send(user, session)))
    assert events["meta"]["advisory_scope"] == events["done"]["advisory_scope"] == SCOPE
    body = client_for(user).get(f"{SESSIONS}/{session}").json()
    assert body["advisory_scope"] == SCOPE
    assert [(m["role"], m["ai_generated"]) for m in body["messages"]] == [("user", False), ("assistant", True)]
    assert body["messages"][1]["content"] == "FAKE answer"  # as streamed, no disclaimer added


def test_advs_t100_log_and_audit(user, session, fake_ai, json_logs):
    fake_ai.script(PATH, answer_events("zebra answer", confidence=0.87, citations=CITATIONS))
    before = AuditLog.objects.count()
    sse(send(user, session, "giraffe question"))
    assert AuditLog.objects.count() == before
    line = next(line for line in json_logs if line["event"] == "advisory.answered")
    assert (line["session_id"], line["user_id"], line["mode"]) == (session, str(user.pk), "investor_dd")
    assert (line["route"], line["confidence"], line["usage_in"]) == ("kb", 0.87, 10), line
    assert line["usage_out"] == 3 and line["duration_ms"] >= 0 and line["startup_id"]
    for word in ("giraffe", "zebra", "It costs 40"):
        assert word not in str(json_logs)


def test_advs_t101_quota_and_budget(user, session, fake_ai):
    metered = []
    ai.register_pre_call(lambda _task, _user: {"model_override": "small"})
    ai.register_post_call(lambda task, who, result: metered.append((task, who.pk, result.model, result.usage)))
    fake_ai.script(PATH, answer_events("40.", usage=(100, 20)))
    sse(send(user, session))
    assert ai_quota.usage(user.pk)["used"] == 120
    assert metered == [("advisory_answer", user.pk, "model-1", {"input_tokens": 100, "output_tokens": 20})]
    assert fake_ai.calls[-1][1]["json"]["model_override"] == "small"
