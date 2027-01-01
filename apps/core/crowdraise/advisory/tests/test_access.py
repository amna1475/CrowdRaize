# mypy: ignore-errors
"""ADVS-F04: who may open which session (ADVS-T79, T81..T83, T98, T115)."""

import uuid
from types import SimpleNamespace

import pytest

from crowdraise import advisory
from crowdraise.accounts.models import Role
from crowdraise.advisory.models import AdvisoryMessage
from crowdraise.advisory.tests.helpers import (
    SESSIONS,
    UserFactory,
    client_for,
    create_session,
    founder,
    investor,
    is_error,
    new_session,
    send,
    sse,
)
from crowdraise.matching.tests.factories import make_startup
from crowdraise.startups.models import ModerationState, Startup

pytestmark = pytest.mark.django_db


@pytest.fixture
def rules(monkeypatch):
    found = []
    monkeypatch.setattr(advisory, "_rules", found)
    return found


@pytest.mark.parametrize(
    ("role", "mode"),
    [
        (Role.INVESTOR, "founder_advisor"),
        (Role.FOUNDER, "investor_dd"),
        (Role.ENGINEER, "investor_dd"),
        (Role.ENGINEER, "founder_advisor"),
        (Role.ADMIN, "investor_dd"),
        (Role.ADMIN, "founder_advisor"),
    ],
)
def test_advs_t79_roles(role, mode):
    is_error(create_session(UserFactory(role=role), make_startup(), mode), 403, "forbidden_role")


def test_advs_t79_anonymous_and_inactive():
    startup = make_startup()
    is_error(create_session(None, startup), 401, "unauthenticated")
    is_error(create_session(investor(pending_onboarding=True), startup), 403, "account_not_active")


def test_advs_t81_what_an_investor_can_ask_about():
    user = investor()
    assert create_session(user, make_startup()).status_code == 201
    for fields in (
        {"status": "draft"},
        {"moderation_state": ModerationState.HIDDEN},
        {"moderation_state": ModerationState.REMOVED},
    ):
        is_error(create_session(user, make_startup(**fields)), 404, "not_found")
    is_error(create_session(user, SimpleNamespace(pk=uuid.uuid4())), 404, "not_found")


def test_advs_t82_a_founder_only_asks_about_their_own_startups():
    owner = founder()
    assert create_session(owner, make_startup(owner=owner), "founder_advisor").status_code == 201
    assert create_session(owner, make_startup(owner=owner, status="draft"), "founder_advisor").status_code == 201
    is_error(create_session(owner, make_startup(), "founder_advisor"), 404, "not_found")


def test_advs_t83_access_rules(rules, json_logs):
    user, draft = investor(), make_startup(status="draft")

    def broken(_user, _startup):
        raise RuntimeError("boom")

    advisory.register_access_rule(broken)
    is_error(create_session(user, draft), 404, "not_found")
    assert any(line["event"] == "advisory.access_rule_failed" for line in json_logs)
    advisory.register_access_rule(lambda who, startup: who == user and startup == draft)
    assert create_session(user, draft).status_code == 201
    is_error(create_session(investor(), draft), 404, "not_found")
    advisory.register_access_rule(lambda _user, _startup: True)
    is_error(create_session(user, make_startup(moderation_state=ModerationState.REMOVED)), 404, "not_found")


def test_advs_t98_access_is_checked_for_every_message(rules):
    user, startup, draft = investor(), make_startup(), make_startup(status="draft")
    advisory.register_access_rule(lambda _user, found: found == draft)
    hidden, by_rule = new_session(user, startup), new_session(user, draft)
    for session in (hidden, by_rule):
        sse(send(user, session))
    Startup.objects.filter(pk=startup.pk).update(moderation_state=ModerationState.HIDDEN)
    rules.clear()
    for session in (hidden, by_rule):
        is_error(send(user, session), 404, "not_found")
        is_error(client_for(user).get(f"{SESSIONS}/{session}"), 404, "not_found")
        assert AdvisoryMessage.objects.filter(session=session).count() == 2


def test_advs_t115_founder_mode(fake_ai):
    owner = founder()
    startup = make_startup(owner=owner)
    session = new_session(owner, startup, "founder_advisor")
    assert [name for name, _ in sse(send(owner, session))] == ["token", "meta", "done"]
    assert fake_ai.calls[-1][1]["json"]["mode"] == "founder_advisor"
    is_error(create_session(investor(), startup, "founder_advisor"), 403, "forbidden_role")
    is_error(create_session(founder(), startup, "founder_advisor"), 404, "not_found")
    is_error(send(founder(), session), 404, "not_found")
