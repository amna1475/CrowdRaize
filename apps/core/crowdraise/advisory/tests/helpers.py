# mypy: ignore-errors
"""Shared helpers of the ADVS tests."""

import copy
import json

from django.db import transaction
from rest_framework.test import APIClient

from crowdraise import events
from crowdraise.accounts.models import Role
from crowdraise.auth.tests.factories import UserFactory
from crowdraise.matching.tests.factories import make_startup
from crowdraise.startups import context
from crowdraise.startups import pitch_steps as ps
from crowdraise.startups.artifacts import KIND_ORDER, templates
from crowdraise.startups.models import Artifact, PitchSession

API = "/api/v1"
SESSIONS = f"{API}/advisory/sessions"
SCOPE = "information_only"
KINDS = KIND_ORDER
MESSAGE_FIELDS = {
    "id",
    "role",
    "content",
    "route",
    "confidence",
    "citations",
    "ai_generated",
    "ai_model",
    "ai_prompt_version",
    "created_at",
}


def investor(**fields):
    return UserFactory(role=Role.INVESTOR, **fields)


def founder(**fields):
    return UserFactory(role=Role.FOUNDER, **fields)


def client_for(user=None):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


def error_code(response):
    return response.json()["error"]["code"]


def is_error(response, status, code):
    assert (response.status_code, error_code(response)) == (status, code), response.content


def sse(response):
    """[(event, data)] of a streaming response."""
    assert response.status_code == 200, response.content
    body = b"".join(response.streaming_content).decode()
    found = []
    for frame in body.strip().split("\n\n"):
        head, data = frame.split("\n")
        found.append((head.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return found


def create_session(user, startup, mode="investor_dd"):
    return client_for(user).post(SESSIONS, {"startup_id": str(startup.pk), "mode": mode}, format="json")


def new_session(user, startup, mode="investor_dd"):
    response = create_session(user, startup, mode)
    assert response.status_code == 201, response.content
    return response.json()["id"]


def send(user, session_id, content="What does it cost?"):
    return client_for(user).post(f"{SESSIONS}/{session_id}/messages", {"content": content}, format="json")


def answer_events(*tokens, route="kb", confidence=0.9, citations=(), usage=(10, 3)):
    """What the AI service streams for one answer."""
    meta = {
        "route": route,
        "confidence": confidence,
        "citations": list(citations),
        "advisory_scope": SCOPE,
        "mode": "investor_dd",
        "retrieved": 1,
        "web_results": 0,
    }
    done = {
        "model": "model-1",
        "prompt_id": "advisory_answer",
        "prompt_version": "v1",
        "usage": {"input_tokens": usage[0], "output_tokens": usage[1]},
        "ai_generated": True,
        "advisory_scope": SCOPE,
    }
    return [
        *({"event": "token", "text": token} for token in tokens),
        {"event": "meta", **meta},
        {"event": "done", **done},
    ]


def feasibility_content():
    content = copy.deepcopy(templates.output_schema("feasibility")["examples"][0])
    content["computed"] = {"score": 65, "verdict": "promising"}
    content["facts"] = {
        "startup_name": "Acme",
        "tagline": "Invoices, sorted",
        "funding_ask_minor": 75_000_000,
        "currency": "USD",
        "equity_pct": "10.00",
        "team": ["Dana"],
    }
    content["assumptions_and_gaps"] = [{"path": "business_model.unit_economics.cac", "text": "No cost data"}]
    return content


def add_artifact(startup, kind="feasibility", version=1, status="ready", content=None, **fields):
    return Artifact.objects.create(
        startup=startup,
        kind=kind,
        version=version,
        context_version=fields.pop("context_version", 1),
        content=content if content is not None else {"overview": {"summary": f"The {kind} of {startup.name}."}},
        format="pdf",
        status=status,
        ai_model="model-1",
        ai_prompt_version=f"artifact_{kind}@v1",
        template_version="t1",
        **fields,
    )


def emit_ready(artifact):
    with transaction.atomic():
        events.emit(
            "artifact.ready",
            {"startup_id": str(artifact.startup_id), "artifact_id": str(artifact.pk), "kind": artifact.kind},
            dedupe_key=f"artifact-ready:{artifact.pk}",
        )


def add_context(startup):
    """Finish the pitch if needed and make a context version; `context.versioned` is emitted."""
    PitchSession.objects.get_or_create(
        startup=startup,
        defaults={
            "steps": [{"key": key, "status": "completed"} for key in ps.KEYS],
            "answers": {key: {"structured": ps.example(key)} for key in ps.KEYS},
        },
    )
    return context.ensure_version(startup)[0]


def with_docs(**fields):
    """A startup with a context version and four ready documents (events emitted, not yet handled)."""
    startup = make_startup(**fields)
    add_context(startup)
    for kind in KINDS:
        emit_ready(add_artifact(startup, kind))
    return startup
