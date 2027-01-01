# mypy: ignore-errors
"""ADVS-F03: `rag.answer` (ADVS-T75..T77)."""

import pytest

from crowdraise.advisory import rag
from crowdraise.advisory.tests.helpers import SCOPE, answer_events, founder, investor
from crowdraise.matching.tests.factories import make_startup
from crowdraise.platform import ai
from crowdraise.platform.ai_budget import AiPaused
from crowdraise.platform.errors import DomainError
from crowdraise.startups.models import ModerationState

pytestmark = pytest.mark.django_db
PATH = "/v1/rag/answer"


def payload(fake_ai):
    return fake_ai.calls[-1][1]["json"]


def test_advs_t75_fake_client_defaults(fake_ai):
    assert set(fake_ai.post("/v1/rag/index", {})) == {"chunk_count", "replaced_chunks", "embedding_provider", "dim"}
    assert fake_ai.post("/v1/rag/delete", {}) == {"deleted_chunks": 0}
    events = list(fake_ai.stream(PATH, {"mode": "mentor"}))
    assert [e["event"] for e in events] == ["token", "meta", "done"]
    assert events[1]["mode"] == "mentor" and events[1]["advisory_scope"] == SCOPE
    fake_ai.script("/v1/rag/delete", {"deleted_chunks": 7})
    fake_ai.script(PATH, [{"event": "error"}])
    assert fake_ai.post("/v1/rag/delete", {}) == {"deleted_chunks": 7}
    assert list(fake_ai.stream(PATH, {})) == [{"event": "error"}]


def test_advs_t76_the_request(fake_ai):
    user = investor()
    startup = make_startup(name="Mine", industry="fintech")
    make_startup(name="Older")
    make_startup(name="N" * 80)
    make_startup(name="Draft", status="draft")
    make_startup(name="Hidden", moderation_state=ModerationState.HIDDEN)
    history = [{"role": "user", "content": f"{i} " + "x" * 5000, "id": i} for i in range(12)]
    rag.answer_text(user, startup, "investor_dd", "Question?", history)
    body = payload(fake_ai)
    assert body["collections"] == [f"startup_{startup.pk}"]
    assert (body["startup_id"], body["startup_name"], body["industry"]) == (str(startup.pk), "Mine", "fintech")
    assert body["other_startup_names"] == ["N" * 80, "Older"]  # newest first
    assert body["history"] == [{"role": "user", "content": h["content"][:4000]} for h in history[-10:]]
    call = fake_ai.calls[-1][1]
    assert (call["path"], call["task"], call["user_id"]) == (PATH, "advisory_answer", str(user.pk))


@pytest.mark.parametrize("mode", ["founder_advisor", "mentor"])
def test_advs_t76_other_modes_also_read_the_knowledge_base(fake_ai, mode):
    startup = make_startup()
    make_startup()
    rag.answer_text(startup.owner, startup, mode, "Question?")
    assert payload(fake_ai)["collections"] == [f"startup_{startup.pk}", "kb_global"]
    assert payload(fake_ai)["other_startup_names"] == []


def test_advs_t76_limits(fake_ai, monkeypatch):
    startup = make_startup()
    with pytest.raises(ValueError):
        rag.answer(founder(), startup, "admin", "Question?")
    monkeypatch.setattr(rag, "MAX_OTHER_NAMES", 2)
    for _ in range(3):
        make_startup()
    rag.answer_text(investor(), startup, "investor_dd", "Question?")
    assert len(payload(fake_ai)["other_startup_names"]) == 2


def test_advs_t77_events_and_text(fake_ai):
    user, startup = investor(), make_startup()
    fake_ai.script(PATH, answer_events("It costs ", "40.", route="web", confidence=0.4, citations=[{"ref": "a"}]))
    found = list(rag.answer(user, startup, "investor_dd", "Question?"))
    assert [type(e) for e in found] == [rag.RagToken, rag.RagToken, rag.RagMeta, rag.RagDone]
    assert found[2].extra == {"advisory_scope": SCOPE, "mode": "investor_dd", "retrieved": 1, "web_results": 0}
    result = rag.answer_text(user, startup, "investor_dd", "Question?")
    assert result == rag.RagAnswer(
        "It costs 40.", "web", 0.4, [{"ref": "a"}], "model-1", "v1", {"input_tokens": 10, "output_tokens": 3}
    )


def test_advs_t77_errors(fake_ai):
    user, startup = investor(), make_startup()
    fake_ai.script(PATH, [{"event": "token", "text": "It"}, {"event": "error", "code": "x", "message": "internal"}])
    with pytest.raises(DomainError) as error:
        rag.answer_text(user, startup, "investor_dd", "Question?")
    assert (error.value.code, error.value.status) == ("ai_unavailable", 503)

    def paused(_task, _user):
        from django.utils import timezone

        raise AiPaused(timezone.now(), "essential_only")

    ai.register_pre_call(paused)
    with pytest.raises(AiPaused):
        rag.answer(user, startup, "investor_dd", "Question?")  # not even iterated
