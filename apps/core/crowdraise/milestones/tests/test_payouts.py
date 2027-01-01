# mypy: ignore-errors
"""MILE-T21 … MILE-T25: founder payout onboarding and the payout account (F04)."""

import pytest
from django.test import Client

from crowdraise.accounts.models import User
from crowdraise.events.models import OutboxEvent
from crowdraise.funding.tests.support import WEBHOOK, make_founder, set_country
from crowdraise.milestones.models import PayoutAccount
from crowdraise.milestones.tests.support import api, drain, onboarded, post
from crowdraise.payments.testing import _state, fake_payments

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _code(response):
    return response.status_code, response.json()["error"]["code"]


def test_mile_t21_onboarding_twice(dcc):
    founder = make_founder()
    first = post(dcc, founder, "/payouts/onboarding")
    second = post(dcc, founder, "/payouts/onboarding")
    assert first.status_code == second.status_code == 200, first.content
    assert first.json()["onboarding_url"].startswith("http") and second.json()["onboarding_url"]
    [account] = PayoutAccount.objects.filter(user=founder)
    assert account.status == "active" and second.json()["status"] == "active"
    created = [c for c in _state().items("calls") if c["method"] == "create_connected_account"]
    assert len({c["kwargs"]["idempotency_key"] for c in created}) == 1
    assert _state().get("connected_accounts", account.provider_account_id) is not None


def test_mile_t22_onboarding_refused(dcc, stranger):
    # Founders and, since DIST-F06, investors may onboard; nobody else.
    User.objects.filter(pk=stranger.pk).update(role="engineer")
    stranger.refresh_from_db()
    assert _code(post(dcc, stranger, "/payouts/onboarding")) == (403, "forbidden_role")
    abroad = make_founder()
    set_country(abroad, "FR")
    assert _code(post(dcc, abroad, "/payouts/onboarding")) == (403, "country_not_supported")
    assert not PayoutAccount.objects.exists()


def test_mile_t23_account_updates(dcc):
    founder = make_founder()
    account = onboarded(dcc, founder)
    with dcc(execute=True):
        fake_payments.simulate_account_updated(account.provider_account_id, payouts_enabled=False)
    drain(dcc)
    account.refresh_from_db()
    assert account.status == "restricted"
    before = OutboxEvent.objects.filter(type="payout_account.activated", payload__user_id=str(founder.pk)).count()
    with dcc(execute=True):
        sent = fake_payments.simulate_account_updated(account.provider_account_id, payouts_enabled=True)
    drain(dcc)
    account.refresh_from_db()
    assert account.status == "active"
    after = OutboxEvent.objects.filter(type="payout_account.activated", payload__user_id=str(founder.pk)).count()
    assert after == before + 1
    with dcc(execute=True):
        replay = Client().post(WEBHOOK, data=sent.body, content_type="application/json", headers=sent.headers)
    drain(dcc)
    assert replay.status_code == 200 and replay.json() == {"status": "duplicate"}
    assert (
        OutboxEvent.objects.filter(type="payout_account.activated", payload__user_id=str(founder.pk)).count() == after
    )


def test_mile_t24_bank_change_event(dcc):
    founder = make_founder()
    account = onboarded(dcc, founder)
    old_ref = account.external_account_ref
    with dcc(execute=True):
        fake_payments.simulate_account_updated(
            account.provider_account_id, external_account_id="ba_changed", bank_last4="4321"
        )
    drain(dcc)
    [event] = OutboxEvent.objects.filter(type="payout_account.bank_changed")
    assert event.payload == {
        "user_id": str(founder.pk),
        "payout_account_id": str(account.pk),
        "old_ref": old_ref,
        "new_ref": "ba_changed",
    }
    assert "4321" not in str(event.payload)
    account.refresh_from_db()
    assert account.bank_last4 == "4321" and account.external_account_ref == "ba_changed"


def test_mile_t25_payout_account_read(dcc):
    founder = make_founder()
    assert _code(api(founder).get("/api/v1/payouts/account")) == (404, "not_found")
    account = onboarded(dcc, founder)
    body = api(founder).get("/api/v1/payouts/account").json()
    assert body["status"] == "active" and body["bank_last4"] == account.bank_last4 and len(body["bank_last4"]) == 4
    assert body["hold_until"] is None and body["onboarded_at"]
