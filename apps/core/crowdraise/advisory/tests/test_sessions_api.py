# mypy: ignore-errors
"""ADVS-F04: sessions (ADVS-T78, T80, T84..T87, T102)."""

import pytest
from drf_spectacular.generators import SchemaGenerator

from crowdraise.advisory.models import AdvisoryMessage, AdvisorySession
from crowdraise.advisory.tests.helpers import (
    MESSAGE_FIELDS,
    SCOPE,
    SESSIONS,
    client_for,
    create_session,
    investor,
    is_error,
    new_session,
)
from crowdraise.matching.tests.factories import make_startup
from crowdraise.startups.models import ModerationState, Startup

pytestmark = pytest.mark.django_db


def test_advs_t78_create():
    startup = make_startup(name="Acme")
    response = create_session(investor(), startup)
    assert response.status_code == 201
    body = response.json()
    session = AdvisorySession.objects.get()
    assert body.pop("created_at")
    assert body == {
        "id": str(session.pk),
        "startup_id": str(startup.pk),
        "startup": {"id": str(startup.pk), "name": "Acme"},
        "mode": "investor_dd",
        "title": "New conversation",
        "last_message_at": None,
        "advisory_scope": SCOPE,
    }


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"mode": "mentor"}, "mode"),
        ({"mode": "nope"}, "mode"),
        ({"startup_id": None}, "startup_id"),
        ({"startup_id": "not-a-uuid"}, "startup_id"),
    ],
)
def test_advs_t80_validation(body, field):
    values = {"startup_id": str(make_startup().pk), "mode": "investor_dd", **body}
    values = {key: value for key, value in values.items() if value is not None}
    response = client_for(investor()).post(SESSIONS, values, format="json")
    is_error(response, 400, "validation_error")
    assert field in response.json()["error"]["details"]["fields"]


def test_advs_t84_session_limit():
    user, startup = investor(), make_startup()
    AdvisorySession.objects.bulk_create(
        AdvisorySession(user=user, startup=startup, mode="investor_dd") for _ in range(99)
    )
    assert create_session(user, startup).status_code == 201
    is_error(create_session(user, startup), 409, "session_limit_reached")
    assert create_session(user, make_startup()).status_code == 201


def test_advs_t85_list():
    user, first, second = investor(), make_startup(), make_startup()
    ids = [new_session(user, first) for _ in range(3)] + [new_session(user, second)]
    new_session(investor(), first)
    client = client_for(user)
    body = client.get(SESSIONS).json()
    assert set(body) == {"results", "next_cursor"} and body["next_cursor"] is None
    assert [s["id"] for s in body["results"]] == ids[::-1]
    assert {s["advisory_scope"] for s in body["results"]} == {SCOPE}
    page = client.get(SESSIONS, {"startup_id": str(first.pk), "limit": 2}).json()
    rest = client.get(SESSIONS, {"startup_id": str(first.pk), "limit": 2, "cursor": page["next_cursor"]}).json()
    assert [s["id"] for s in page["results"] + rest["results"]] == ids[2::-1] and rest["next_cursor"] is None
    for limit in ("0", "101", "x"):
        is_error(client.get(SESSIONS, {"limit": limit}), 400, "validation_error")
    is_error(client.get(SESSIONS, {"cursor": "not a cursor"}), 400, "invalid_cursor")


def test_advs_t86_list_after_access_is_lost():
    user, startup = investor(), make_startup()
    new_session(user, startup)
    Startup.objects.filter(pk=startup.pk).update(moderation_state=ModerationState.HIDDEN)
    is_error(client_for(user).get(SESSIONS, {"startup_id": str(startup.pk)}), 404, "not_found")
    assert client_for(user).get(SESSIONS).json()["results"] == []


def test_advs_t87_detail():
    user = investor()
    session = new_session(user, make_startup())
    AdvisoryMessage.objects.bulk_create(
        AdvisoryMessage(
            session_id=session,
            role="assistant" if i % 2 else "user",
            content=f"message {i}",
            route="kb" if i % 2 else None,
            confidence="0.870" if i % 2 else None,
            ai_generated=bool(i % 2),
        )
        for i in range(250)
    )
    body = client_for(user).get(f"{SESSIONS}/{session}").json()
    assert [m["content"] for m in body["messages"]] == [f"message {i}" for i in range(50, 250)]
    assert body["messages_truncated"] is True and body["advisory_scope"] == SCOPE
    assert set(body["messages"][0]) == MESSAGE_FIELDS
    assert [m["confidence"] for m in body["messages"][:2]] == [None, 0.87]
    is_error(client_for(investor()).get(f"{SESSIONS}/{session}"), 404, "not_found")
    AdvisoryMessage.objects.filter(content__in=[f"message {i}" for i in range(50)]).delete()
    assert client_for(user).get(f"{SESSIONS}/{session}").json()["messages_truncated"] is False


def test_advs_t102_openapi():
    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    found = {
        op["operationId"]: op
        for path, ops in paths.items()
        if "/advisory/" in path
        for op in ops.values()
        if isinstance(op, dict) and "operationId" in op
    }
    names = {"advisory_sessions_list", "advisory_sessions_create", "advisory_sessions_retrieve"}
    assert set(found) == names | {"advisory_messages_create"}
    for word in ("token", "meta", "done", "error"):
        assert f"`{word}`" in found["advisory_messages_create"]["description"]
    text = str(found)
    for code in (
        "ai_unavailable",
        "ai_paused",
        "ai_quota_exceeded",
        "rate_limited",
        "message_in_progress",
        "session_limit_reached",
        "forbidden_role",
        "not_found",
        "validation_error",
    ):
        assert f"'code': '{code}'" in text, code
