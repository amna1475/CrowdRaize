# mypy: ignore-errors
"""ASST-F03, the Core half: POST /assistant/ask, storage and history (docs/16-asst/tests/README.md §4)."""

import json

import pytest

from crowdraise.accounts.models import Role
from crowdraise.assistant.models import AssistantMessage, AssistantThread
from crowdraise.assistant.tests import support as s
from crowdraise.auth.tests.factories import UserFactory
from crowdraise.contracts.tests.helpers import client_for
from crowdraise.platform import providers

pytestmark = pytest.mark.django_db(transaction=True)

ASK = "/api/v1/assistant/ask"
HISTORY = "/api/v1/assistant/history"
AI_PATH = "/v1/graphs/assistant"
DISCLAIMER = "AI output is informational only and is not investment advice."


def call(tool, startup, ok=True, **extra):
    return {
        "event": "tool_call",
        "tool": tool,
        "startup_id": str(startup.pk),
        "args": {},
        "ts": "2026-12-31T10:00:00Z",
        "ok": ok,
        "reason": None if ok else "unavailable",
        "duration_ms": 5,
        **extra,
    }


def done(**extra):
    return {
        "event": "done",
        "model": "claude-sonnet-5-5",
        "prompt_id": "assistant_answer",
        "prompt_version": "v1",
        "usage": {"input_tokens": 100, "output_tokens": 20},
        "advisory_scope": "information_only",
        "intents": ["sprint_progress"],
        "sources": [],
        "freshness_note": "Jira data from 12 minutes ago.",
        "refused": False,
        "advice_refused": False,
        "truncated": False,
        **extra,
    }


def ai():
    return providers.get("llm")


def script(startup, *, answer=("Sprint 4 is ", "40% done."), calls=None, **end):
    events = [
        {"event": "intent", "intents": ["sprint_progress"], "startups": [{"id": str(startup.pk), "name": "Acme"}]},
        *(calls if calls is not None else [call("jira_sprint", startup)]),
        *({"event": "token", "text": part} for part in answer),
        done(**end),
    ]
    ai().script(AI_PATH, events)


def post(user, question="How is the sprint going?", startup=None):
    body = {"question": question}
    if startup is not None:
        body["startup_id"] = str(getattr(startup, "pk", startup))
    return client_for(user).post(ASK, body, format="json")


def read(response):
    assert response.status_code == 200, response.content
    frames = b"".join(response.streaming_content).decode().strip().split("\n\n")
    return [(f.split("\n")[0][7:], json.loads(f.split("\n")[1][6:])) for f in frames]


def names(events):
    return [name for name, _ in events]


def test_asst_t25_events_in_order_and_both_messages_stored():
    p = s.portfolio()
    source = {"tool": "jira_sprint", "startup_id": str(p["a"].pk), "fetched_at": "2026-12-31T10:00:00Z", "ref": "r"}
    script(p["a"], sources=[source])
    events = read(post(p["investor"], startup=p["a"]))
    assert names(events) == ["intent", "tool_call", "token", "token", "done"]
    assert events[1][1] == {"tool": "jira_sprint", "startup_id": str(p["a"].pk), "ok": True}
    end = events[-1][1]
    assert end["sources"] == [source] and end["freshness_note"] == "Jira data from 12 minutes ago."
    assert end["ai_generated"] is True and end["advisory_scope"] == "information_only"
    assert end["disclaimer"] == DISCLAIMER  # T44
    assert (end["ai_model"], end["ai_prompt_version"]) == ("claude-sonnet-5-5", "assistant_answer@v1")
    question, answer = AssistantMessage.objects.order_by("created_at")
    assert (question.role, question.content) == ("user", "How is the sprint going?")
    assert (answer.role, answer.content, str(answer.pk)) == ("assistant", "Sprint 4 is 40% done.", end["message_id"])
    assert answer.intent == ["sprint_progress"] and answer.sources == [source]
    thread = AssistantThread.objects.get()
    assert (str(thread.pk), thread.scope, thread.startup_id) == (end["thread_id"], "startup", p["a"].pk)
    sent = ai().calls[-1][1]
    assert sent["user_id"] == str(p["investor"].pk) and sent["task"] == "assistant_answer"


def test_asst_t38_the_stored_log_has_every_call_including_failed_ones():
    p = s.portfolio()
    script(p["a"], calls=[call("jira_sprint", p["a"]), call("jira_search", p["a"], ok=False, args={"query": "x"})])
    read(post(p["investor"], startup=p["a"]))
    log = AssistantMessage.objects.get(role="assistant").tool_calls
    assert [(c["tool"], c["args"], c["ok"], c["ts"]) for c in log] == [
        ("jira_sprint", {}, True, "2026-12-31T10:00:00Z"),
        ("jira_search", {"query": "x"}, False, "2026-12-31T10:00:00Z"),
    ]


def test_asst_t38_core_logs_each_tool_call_with_argument_names_only(caplog):
    p = s.portfolio()
    with caplog.at_level("INFO"):
        s.tool("jira_search", p["investor"], p["a"], query="SECRET-TERM")
        s.tool("jira_sprint", p["investor"], p["x"])
    lines = [r.getMessage() for r in caplog.records]
    assert any("'assistant.tool'" in m and "'arg_names': ['query']" in m for m in lines)
    assert not any("SECRET-TERM" in m for m in lines if "assistant." in m)
    assert any("assistant.tool_refused" in m for m in lines)


def test_asst_t26_a_portfolio_question_uses_the_portfolio_thread_and_history_context():
    p = s.portfolio()
    script(p["a"], answer=("First.",))
    read(post(p["investor"], "How are they all doing?"))
    script(p["a"], answer=("Second.",))
    read(post(p["investor"], "And now?"))
    thread = AssistantThread.objects.get()
    assert (thread.scope, thread.startup_id) == ("portfolio", None) and thread.messages.count() == 4
    assert ai().calls[-1][1]["json"]["history"] == [
        {"role": "user", "content": "How are they all doing?"},
        {"role": "assistant", "content": "First."},
    ]


def test_asst_t30_a_startup_outside_the_portfolio_is_a_stored_refusal_not_a_403():
    p = s.portfolio()
    ai().script(
        AI_PATH,
        [
            {"event": "token", "text": "I can only discuss startups in your portfolio."},
            done(refused=True, intents=[], freshness_note="", model=""),
        ],
    )
    events = read(post(p["investor"], startup=p["x"]))
    assert names(events) == ["token", "done"] and events[-1][1]["refused"] is True
    row = AssistantMessage.objects.get(role="assistant")
    assert row.refused and row.tool_calls == [] and row.thread.startup_id == p["x"].pk


def test_asst_t30_an_unknown_startup_id_is_stored_in_the_portfolio_thread():
    p = s.portfolio()
    ai().script(AI_PATH, [{"event": "token", "text": "No."}, done(refused=True)])
    read(post(p["investor"], startup="00000000-0000-4000-8000-000000000000"))
    assert AssistantThread.objects.get().scope == "portfolio"


@pytest.mark.parametrize(("length", "status"), [(0, 400), (1000, 200), (1001, 400)])
def test_asst_t33_question_length(length, status):
    p = s.portfolio()
    script(p["a"])
    response = post(p["investor"], "q" * length)
    assert response.status_code == status
    if status == 200:
        read(response)
    else:
        assert response.json()["error"]["code"] == "validation_error"


def test_asst_t34_one_question_at_a_time_and_a_disconnect_stores_nothing():
    p = s.portfolio()
    script(p["a"])
    first = post(p["investor"])
    second = post(p["investor"])
    assert second.status_code == 409 and second.json()["error"]["code"] == "assistant_busy"
    next(iter(first.streaming_content))
    first.close()
    assert AssistantMessage.objects.count() == 0 and AssistantThread.objects.count() == 0
    script(p["a"])
    assert names(read(post(p["investor"])))[-1] == "done"


@pytest.mark.parametrize(
    "events",
    [
        [{"event": "error", "code": "ai_unavailable", "message": "The AI service failed."}],
        [{"event": "token", "text": "half"}, {"event": "error", "code": "ai_unavailable", "message": "x"}],
        [{"event": "token", "text": "half"}],
    ],
)
def test_asst_t35_a_failed_stream_is_an_error_event_and_stores_nothing(events):
    p = s.portfolio()
    ai().script(AI_PATH, events)
    got = read(post(p["investor"]))
    assert got[-1][0] == "error" and got[-1][1]["code"] == "ai_unavailable"
    assert AssistantMessage.objects.count() == 0
    script(p["a"])
    assert names(read(post(p["investor"])))[-1] == "done"  # the lock was freed


def test_asst_t35_exhausted_quota_is_refused_before_the_stream(settings):
    p = s.portfolio()
    settings.AI_DAILY_TOKEN_QUOTA = 0
    response = post(p["investor"])
    assert response.status_code == 429 and response.json()["error"]["code"] == "ai_quota_exceeded"
    assert AssistantMessage.objects.count() == 0 and not ai().calls


def test_asst_t36_history_is_newest_first_paged_and_private():
    p = s.portfolio()
    for n in range(3):
        script(p["a"], answer=(f"Answer {n}.",))
        read(post(p["investor"], f"Question {n}?", startup=p["a"]))
    client = client_for(p["investor"])
    page = client.get(HISTORY, {"startup_id": str(p["a"].pk), "limit": 4}).json()
    assert [m["content"] for m in page["results"]] == ["Answer 2.", "Question 2?", "Answer 1.", "Question 1?"]
    assert page["results"][0]["tool_calls"][0]["tool"] == "jira_sprint" and page["results"][0]["ai_generated"] is True
    rest = client.get(HISTORY, {"startup_id": str(p["a"].pk), "cursor": page["next_cursor"]}).json()
    assert [m["content"] for m in rest["results"]] == ["Answer 0.", "Question 0?"] and rest["next_cursor"] is None
    assert client.get(HISTORY).json()["results"] == []  # the portfolio thread is separate
    other = client_for(UserFactory(role=Role.INVESTOR)).get(HISTORY, {"startup_id": str(p["a"].pk)})
    assert other.status_code == 200 and other.json()["results"] == []
    assert client.get(HISTORY, {"startup_id": "nope"}).status_code == 400


@pytest.mark.parametrize("role", [Role.FOUNDER, Role.ENGINEER, Role.ADMIN])
def test_asst_t37_investors_only(role):
    user = UserFactory(role=role)
    for response in (post(user), client_for(user).get(HISTORY)):
        assert response.status_code == 403, response.content
    assert not ai().calls


def test_asst_t37_signed_out_and_throttled(settings):
    from rest_framework.test import APIClient

    p = s.portfolio()
    assert APIClient().post(ASK, {"question": "q"}, format="json").status_code == 401
    settings.THROTTLE_AI_USER = "1/min"
    script(p["a"])
    read(post(p["investor"]))
    assert post(p["investor"]).status_code == 429


def test_asst_t43_core_logs_hold_no_question_or_answer(caplog):
    p = s.portfolio()
    script(p["a"], answer=("SECRET-ANSWER",))
    with caplog.at_level("DEBUG"):
        read(post(p["investor"], "SECRET-QUESTION"))
    assert "SECRET" not in caplog.text


def test_asst_t48_openapi_lists_both_endpoints():
    from drf_spectacular.generators import SchemaGenerator

    schema = SchemaGenerator().get_schema(request=None, public=True)
    operations = {op["operationId"]: op for path in schema["paths"].values() for op in path.values()}
    assert {"assistant_ask", "assistant_history"} <= set(operations)
    assert "tool_call" in operations["assistant_ask"]["description"]
    assert not [path for path in schema["paths"] if "internal/assistant" in path]
