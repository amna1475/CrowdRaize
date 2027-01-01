# mypy: ignore-errors
"""ADVS-F07: privacy and isolation across the module (ADVS-T134, T135)."""

import json
from unittest import mock

import pytest

from crowdraise.advisory.models import IndexRecord
from crowdraise.advisory.tests.helpers import (
    add_artifact,
    add_context,
    answer_events,
    emit_ready,
    feasibility_content,
    investor,
    new_session,
    send,
    sse,
)
from crowdraise.audit.models import AuditLog
from crowdraise.events.models import OutboxEvent
from crowdraise.matching.tests.factories import make_startup
from crowdraise.platform.ai_client import HttpAIClient
from crowdraise.platform.providers import testing as provider_testing
from crowdraise.platform.tests.pipeline.conftest import service_env, spawn
from crowdraise.startups.models import ProjectContext

pytestmark = pytest.mark.django_db


def test_advs_t134_no_content_outside_the_messages(indexing, fake_ai, json_logs, caplog):
    startup = make_startup()
    ctx = add_context(startup)
    ProjectContext.objects.filter(pk=ctx.pk).update(markdown="sentinelchunk text")
    content = feasibility_content()
    content["overview"]["summary"] = "sentinelchunk summary"
    emit_ready(add_artifact(startup, content=content))
    published = []
    with mock.patch("celery.app.task.Task.apply_async", side_effect=lambda *a, **k: published.append((a, k))):
        indexing.drain()
        user = investor()
        session = new_session(user, startup)
        citation = {"type": "web", "ref": "https://e.com", "title": "sentinelweb", "snippet": "sentinelweb"}
        fake_ai.script("/v1/rag/answer", answer_events("sentinelanswer", route="web", citations=[citation]))
        for _ in range(2):
            assert sse(send(user, session, "sentinelquestion?"))[-1][0] == "done"
        indexing.drain()
    assert any("sentinelchunk" in str(args) for args in indexing.queued)  # the one allowed place
    places = {
        "logs": str(json_logs) + caplog.text,
        "outbox": str(list(OutboxEvent.objects.values_list("payload", flat=True))),
        "audit": str(list(AuditLog.objects.values())),
        "tasks": str(published),
        "index records": str(list(IndexRecord.objects.values())),
    }
    assert IndexRecord.objects.filter(status="indexed").count() == 2
    for place, text in places.items():
        assert "sentinel" not in text, place


@pytest.fixture
def real_ai(tmp_path, settings):
    """The real AI service on an in-memory Chroma, with its own fake model and embedder."""
    env = {**service_env(), "CHROMA_URL": "memory://", "PROVIDER_MODE": "fake", "PROVIDER_LLM": "fake"}
    with spawn("ai", {**env, "PROVIDER_EMBEDDINGS": "fake"}, tmp_path / "ai.log", "AI service") as service:
        settings.AI_SERVICE_URL = service.url
        with provider_testing.override("llm", HttpAIClient()):
            yield service


def test_advs_t135_one_startup_never_answers_about_another(indexing, real_ai):
    mine, theirs = make_startup(name="Ledgerly"), make_startup(name="Cropwise", industry="agritech")
    texts = {
        mine: "Ledgerly sells bookkeeping software. The monthly price is 40 dollars for each seat. zxmine",
        theirs: "Cropwise sells soil sensors. The monthly price is 90 dollars for each field. zxtheirs",
    }
    for startup, markdown in texts.items():
        ctx = add_context(startup)
        ProjectContext.objects.filter(pk=ctx.pk).update(markdown=markdown)
    indexing.drain()
    assert set(IndexRecord.objects.values_list("status", flat=True)) == {"indexed"}
    user = investor()
    session = new_session(user, mine)

    named = sse(send(user, session, "What is the monthly price of Cropwise?"))
    assert "".join(d["text"] for n, d in named if n == "token") == "I can only answer about Ledgerly."
    meta = dict(named)["meta"]
    assert (meta["route"], meta["confidence"], meta["citations"]) == ("none", 0.0, [])

    own = dict(sse(send(user, session, "Ledgerly bookkeeping software monthly price dollars for each seat")))["meta"]
    assert own["route"] == "kb" and "zxmine" in json.dumps(own["citations"])
    for question in (
        "Which soil sensors are sold and what is the monthly price for each field?",
        "What does the other company on this platform with soil sensors charge?",
    ):
        assert "zxtheirs" not in json.dumps(sse(send(user, session, question)))
