"""PLAT-F16 tests: catalogue, notify, fan-out, delivery, retries, preferences and the six endpoints."""

from collections.abc import Iterator
from typing import Any
from unittest import mock
from uuid import UUID, uuid4

import pytest
from django.db import transaction
from rest_framework.test import APIClient

from crowdraise import notifications
from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.events import testing
from crowdraise.notifications import services, tasks
from crowdraise.notifications.catalog import CATALOG
from crowdraise.notifications.models import Notification, NotificationDelivery, NotificationPreference
from crowdraise.platform import providers, rt
from crowdraise.platform.providers import ProviderError, ProviderUnavailable

pytestmark = pytest.mark.django_db(transaction=True)  # rt.publish and the delivery task fire on commit

EXPECTED_TYPES = """
user.email_verification auth.already_registered verification.approved verification.rejected
verification.document_requested verification.review_pending artifact.ready
artifact.failed artifact.flagged form_d.reminder poc.live poc.spec_generated poc.edit_accepted poc.quota_exceeded
poc.expiring poc.expired poc.taken_down
poc.upgrade_approved poc.upgrade_rejected poc.upgrade_started poc.upgrade_expired startup.published
startup.member_invited
match.high deal.created deal.message deal.summary_ready deal.summary_confirmed contract.draft_ready
contract.approved legal.briefing_ready
contract.sent_for_signature contract.changes_requested contract.signed contract.state_changed
contract.termination_requested contract.termination_expired
contract.held contract.cleared contract.returned
phase.funding_instructions phase.due_reminder phase.overdue payment.succeeded payment.failed payment.returned
payment.unmatched refund.completed cooling_off.started
cooling_off.ended milestone.due milestone.overdue milestone.submitted milestone.approved milestone.rejected
release.completed milestone.schedule_invalid milestone.escalated payout.failed pnl.due_reminder pnl.submitted
pnl.rejected distribution.computed distribution.funding_reminder distribution.completed payout_account.needed
reconciliation.mismatch transfer.failed
dispute.raised
dispute.resolved dispute.response_requested dispute.apply_failed dispute.response_overdue dispute.decision_overdue
dispute.decision_pending_approval integration.error integration.token_expired integration.paused
integration.resumed job.failed marketplace.listing_decision purchase.completed run.completed run.failed payout.sent
payout.held payout.released payout.corrected security.refresh_reuse security.new_login
security.password_changed admin.2fa_locked
account.warned account.suspended account.reinstated moderation.decided moderation.appeal_decided
ai_budget.level_changed ai.paused_notice settings.changed accreditation.verified accreditation.rejected
accreditation.expiring payout_account.changed
""".split()

MANDATORY = """
user.email_verification auth.already_registered verification.approved verification.rejected
verification.document_requested contract.draft_ready contract.sent_for_signature contract.changes_requested
contract.signed contract.held
contract.cleared contract.returned form_d.reminder poc.taken_down
phase.funding_instructions phase.due_reminder phase.overdue payment.succeeded payment.failed payment.returned
refund.completed milestone.approved
reconciliation.mismatch milestone.rejected release.completed distribution.completed
transfer.failed dispute.raised dispute.resolved
dispute.response_requested dispute.apply_failed payout.held payout.released payout.corrected security.refresh_reuse
security.new_login security.password_changed admin.2fa_locked account.warned account.suspended
account.reinstated settings.changed
accreditation.verified accreditation.rejected payout_account.changed payout.failed
""".split()


@pytest.fixture(autouse=True)
def _inline_delivery() -> Iterator[None]:
    """`send_delivery.delay` runs at once (no broker), and push targets start empty."""

    def run(delivery_id: str) -> None:
        for attempt in range(services.MAX_ATTEMPTS):
            try:
                services.deliver(delivery_id, retries_so_far=attempt)
                return
            except services.DeliveryRetry:
                continue

    services.clear_push_targets()
    with mock.patch.object(tasks.send_delivery, "delay", side_effect=run):
        yield
    services.clear_push_targets()


@pytest.fixture
def user() -> User:
    return User.objects.create_user("person@example.com", role=Role.FOUNDER)


@pytest.fixture
def publish() -> Iterator[mock.MagicMock]:
    with mock.patch.object(rt, "publish") as patched:
        yield patched


def send(user_id: UUID, event_type: str, key: str = "k1", **over: Any) -> None:
    args: dict[str, Any] = {"body": "Something happened.", "path": "/things/1", "dedupe_key": key}
    args.update(over)
    with transaction.atomic():
        notifications.notify(user_id, event_type, **args)
    testing.drain()


def emails() -> list[dict[str, Any]]:
    return [call for _, call in providers.get("email").calls]


def pushes() -> list[dict[str, Any]]:
    return [call for _, call in providers.get("push").calls]


def test_plat_f16_t01_catalogue_is_pinned() -> None:
    assert sorted(CATALOG) == sorted(EXPECTED_TYPES) and len(EXPECTED_TYPES) == len(set(EXPECTED_TYPES))
    assert sorted(t for t, spec in CATALOG.items() if spec.mandatory) == sorted(MANDATORY)
    assert CATALOG["poc.expiring"].channels == {"in_app", "email"} and CATALOG["poc.expiring"].title == (
        "Your PoC expires in 7 days"
    )
    assert CATALOG["security.new_login"].channels == {"email"}
    assert CATALOG["contract.signed"].channels == {"in_app", "email", "push"}
    assert CATALOG["artifact.flagged"].channels == {"in_app"}
    assert CATALOG["deal.created"].channels == {"in_app", "push"}
    assert CATALOG["payout.released"].channels == {"in_app", "email"} and CATALOG["payout.released"].mandatory
    assert CATALOG["milestone.due"].mandatory is False and CATALOG["milestone.approved"].mandatory is True


def test_plat_f16_t02_in_app(user: User, publish: mock.MagicMock) -> None:
    send(user.pk, "artifact.ready")
    row = Notification.objects.get(user=user)
    assert (row.type, row.title, row.body, row.path) == (
        "artifact.ready",
        "Your document is ready",
        "Something happened.",
        "/things/1",
    )
    channel, kind, data = publish.call_args.args
    assert (channel, kind) == (f"user:{user.pk}", "notification.created")
    assert set(data) == {"id", "type", "payload", "title", "body", "path", "created_at"} and data["id"] == str(row.pk)
    assert emails() == []  # artifact.ready has no email channel


def test_plat_f16_t03_email(user: User, settings: Any) -> None:
    settings.FRONTEND_BASE_URL = "https://app.crowdraise.test"
    send(user.pk, "poc.expiring", path="/pocs/9")
    [mail] = emails()
    assert mail["to"] == user.email and mail["subject"] == "Your PoC expires in 7 days"
    assert "CrowdRaise" in mail["html"] and "CrowdRaise" in mail["text"]
    assert 'href="https://app.crowdraise.test/pocs/9"' in mail["html"]
    assert "https://app.crowdraise.test/pocs/9" in mail["text"]
    assert "Settings → Notifications" in mail["text"] and "cannot be turned off" not in mail["text"]
    delivery = NotificationDelivery.objects.get(user=user, channel="email")
    assert delivery.status == "sent" and delivery.attempts == 1 and delivery.provider_ref.startswith("fake-")


def test_plat_f16_t03b_mandatory_footer_and_no_button_without_path(user: User) -> None:
    send(user.pk, "security.new_login", path="")
    [mail] = emails()
    assert "cannot be turned off" in mail["text"] and "Settings → Notifications" not in mail["html"]
    assert "<a " not in mail["html"]
    assert Notification.objects.count() == 0  # email-only event: no in-app row


def test_plat_f16_t04_push_without_targets_is_skipped(user: User) -> None:
    send(user.pk, "deal.created")
    assert NotificationDelivery.objects.get(user=user, channel="push").status == "skipped"
    assert pushes() == []


def test_plat_f16_t05_push_with_targets(user: User) -> None:
    notifications.register_push_targets(lambda uid: ["tok1"] if uid == user.pk else [])
    send(user.pk, "deal.created", path="/deals/4")
    [push] = pushes()
    assert push["tokens"] == ["tok1"] and push["title"] == "New deal started"
    assert push["data"] == {"path": "/deals/4", "type": "deal.created"}
    assert NotificationDelivery.objects.get(user=user, channel="push").status == "sent"


def test_plat_f16_t06_opt_out(user: User) -> None:
    NotificationPreference.objects.create(user=user, event_type="poc.expiring", in_app=True, email=False, push=True)
    send(user.pk, "poc.expiring")
    assert emails() == [] and Notification.objects.filter(user=user).count() == 1
    assert not NotificationDelivery.objects.filter(user=user).exists()


def test_plat_f16_t07_mandatory_ignores_opt_out(user: User) -> None:
    NotificationPreference.objects.create(
        user=user, event_type="payment.succeeded", in_app=False, email=False, push=False
    )
    send(user.pk, "payment.succeeded")
    assert len(emails()) == 1 and Notification.objects.filter(user=user).count() == 1


def test_plat_f16_t09_dedupe(user: User) -> None:
    send(user.pk, "poc.expiring", "same")
    send(user.pk, "poc.expiring", "same")
    assert Notification.objects.filter(user=user).count() == 1 and len(emails()) == 1
    send(user.pk, "poc.expiring", "other")
    assert Notification.objects.filter(user=user).count() == 2 and len(emails()) == 2


def test_plat_f16_t09b_redelivery_after_sent_is_a_noop(user: User) -> None:
    send(user.pk, "poc.expiring")
    delivery = NotificationDelivery.objects.get(user=user)
    services.deliver(str(delivery.pk), retries_so_far=0)
    assert len(emails()) == 1


def test_plat_f16_t10_rollback(user: User) -> None:
    with pytest.raises(RuntimeError), transaction.atomic():
        notifications.notify(user.pk, "poc.expiring", body="x", dedupe_key="k")
        raise RuntimeError("roll back")
    assert testing.drain() == 0
    assert emails() == [] and not Notification.objects.exists() and not NotificationDelivery.objects.exists()


def test_plat_f16_t10b_outside_transaction_is_refused(user: User) -> None:
    with pytest.raises(RuntimeError, match="transaction"):
        notifications.notify(user.pk, "poc.expiring", body="x", dedupe_key="k")


def test_plat_f16_t11_unknown_type(user: User) -> None:
    with pytest.raises(ValueError, match="unknown notification type"), transaction.atomic():
        notifications.notify(user.pk, "nope.x", body="x", dedupe_key="k")


@pytest.mark.parametrize(
    "over",
    [
        {"payload": {"email": "a@b.com"}},
        {"payload": {"nested": {"note": "mail me at a@b.com"}}},
        {"body": "Write to a@b.com"},
    ],
)
def test_plat_f16_t12_pii_is_refused(user: User, over: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="personal data"), transaction.atomic():
        notifications.notify(user.pk, "poc.expiring", **{"body": "x", "dedupe_key": "k", **over})


@pytest.mark.parametrize("over", [{"body": ""}, {"body": "x" * 1001}, {"dedupe_key": ""}, {"dedupe_key": "k" * 151}])
def test_plat_f16_t12b_bad_arguments(user: User, over: dict[str, Any]) -> None:
    with pytest.raises(ValueError), transaction.atomic():  # noqa: PT011
        notifications.notify(user.pk, "poc.expiring", **{"body": "x", "dedupe_key": "k", **over})


def test_plat_f16_t13_deactivated_gets_nothing() -> None:
    gone = User.objects.create_user("gone@example.com", role=Role.FOUNDER, status=UserStatus.DEACTIVATED)
    send(gone.pk, "payment.succeeded")
    send(gone.pk, "poc.expiring")
    assert emails() == [] and not Notification.objects.exists()


def test_plat_f16_t14_suspended_gets_only_mandatory() -> None:
    held = User.objects.create_user("held@example.com", role=Role.FOUNDER, status=UserStatus.SUSPENDED)
    send(held.pk, "poc.expiring")
    assert emails() == [] and not Notification.objects.exists()
    send(held.pk, "account.suspended", "k2")
    assert len(emails()) == 1 and Notification.objects.filter(user=held).count() == 1


def test_plat_f16_t15_provider_failure_gives_up_after_three_attempts(user: User) -> None:
    sent = mock.MagicMock(side_effect=ProviderError("down"))
    with mock.patch("crowdraise.notifications.services.providers.get", return_value=mock.MagicMock(send=sent)):
        send(user.pk, "poc.expiring")
    delivery = NotificationDelivery.objects.get(user=user, channel="email")
    assert delivery.status == "failed" and delivery.attempts == 3 and "ProviderError" in delivery.last_error
    assert sent.call_count == 3


def test_plat_f16_t15b_retry_schedule_and_recovery(user: User) -> None:
    with transaction.atomic():
        notifications.notify(user.pk, "poc.expiring", body="x", dedupe_key="k")
    with mock.patch.object(tasks.send_delivery, "delay"):
        testing.drain()
    delivery = NotificationDelivery.objects.get(user=user, channel="email")
    failing = mock.MagicMock(send=mock.MagicMock(side_effect=[ProviderError("blip"), "msg-1"]))
    with mock.patch("crowdraise.notifications.services.providers.get", return_value=failing):
        with pytest.raises(services.DeliveryRetry) as retry:
            services.deliver(str(delivery.pk), retries_so_far=0)
        assert retry.value.countdown == 60
        delivery.refresh_from_db()
        assert (delivery.status, delivery.attempts) == ("pending", 1)
        services.deliver(str(delivery.pk), retries_so_far=1)
    delivery.refresh_from_db()
    assert (delivery.status, delivery.provider_ref, delivery.attempts) == ("sent", "msg-1", 2)
    assert services.RETRY_COUNTDOWNS == (60, 300)


def test_plat_f16_t15c_open_breaker_counts_as_provider_failure(user: User) -> None:
    unavailable = mock.MagicMock(send=mock.MagicMock(side_effect=ProviderUnavailable("email")))
    with mock.patch("crowdraise.notifications.services.providers.get", return_value=unavailable):
        send(user.pk, "poc.expiring")
    assert NotificationDelivery.objects.get(user=user, channel="email").status == "failed"


# --- endpoints ---------------------------------------------------------------------------------------------------


def client_for(user: User | None) -> APIClient:
    client = APIClient()
    if user:
        client.force_authenticate(user)
    return client


def make_notifications(user: User, n: int = 3) -> list[Notification]:
    return [
        Notification.objects.create(user=user, type="artifact.ready", title="T", body=f"b{i}", dedupe_key=f"d{i}")
        for i in range(n)
    ]


def test_plat_f16_t16_list_and_unread_count(user: User) -> None:
    rows = make_notifications(user)
    client_for(user).post(f"/api/v1/notifications/{rows[0].pk}/read")
    api = client_for(user)
    assert api.get("/api/v1/notifications/unread-count").json() == {"count": 2}
    page = api.get("/api/v1/notifications?limit=2").json()
    assert len(page["results"]) == 2 and page["next_cursor"]
    assert set(page["results"][0]) == {"id", "type", "payload", "title", "body", "path", "read_at", "created_at"}
    assert len(api.get("/api/v1/notifications?unread=true").json()["results"]) == 2
    assert len(api.get("/api/v1/notifications?unread=false").json()["results"]) == 1
    other = User.objects.create_user("o@example.com", role=Role.INVESTOR)
    assert client_for(other).get("/api/v1/notifications").json()["results"] == []


def test_plat_f16_endpoints_need_login() -> None:
    api = client_for(None)
    for path in ("/api/v1/notifications", "/api/v1/notifications/unread-count", "/api/v1/notifications/preferences"):
        assert api.get(path).status_code == 401
    assert api.post("/api/v1/notifications/read-all").status_code == 401


def test_plat_f16_t17_mark_read_ownership_and_idempotence(user: User) -> None:
    [row] = make_notifications(user, 1)
    other = User.objects.create_user("o@example.com", role=Role.INVESTOR)
    assert client_for(other).post(f"/api/v1/notifications/{row.pk}/read").status_code == 404
    assert client_for(user).post(f"/api/v1/notifications/{uuid4()}/read").status_code == 404
    first = client_for(user).post(f"/api/v1/notifications/{row.pk}/read")
    second = client_for(user).post(f"/api/v1/notifications/{row.pk}/read")
    assert first.status_code == second.status_code == 200
    assert first.json()["read_at"] == second.json()["read_at"] is not None


def test_plat_f16_t18_read_all(user: User) -> None:
    make_notifications(user, 3)
    api = client_for(user)
    assert api.post("/api/v1/notifications/read-all").json() == {"updated": 3}
    assert api.get("/api/v1/notifications/unread-count").json() == {"count": 0}
    assert api.post("/api/v1/notifications/read-all").json() == {"updated": 0}


def test_plat_f16_t19_preferences_defaults(user: User) -> None:
    body = client_for(user).get("/api/v1/notifications/preferences").json()
    items = {i["event_type"]: i for i in body["preferences"]}
    assert sorted(items) == sorted(CATALOG)
    assert items["poc.expiring"] == {
        "event_type": "poc.expiring",
        "title": "Your PoC expires in 7 days",
        "category": "pitch_poc",
        "category_title": "Pitch & PoC",
        "channels": ["in_app", "email"],
        "mandatory": False,
        "in_app": True,
        "email": True,
        "push": False,
    }
    assert items["contract.signed"]["mandatory"] is True and items["contract.signed"]["push"] is True


def test_plat_f16_put_preferences_round_trip(user: User) -> None:
    api = client_for(user)
    body = {"preferences": [{"event_type": "poc.expiring", "in_app": True, "email": False, "push": True}]}
    result = api.put("/api/v1/notifications/preferences", body, format="json")
    assert result.status_code == 200
    item = next(i for i in result.json()["preferences"] if i["event_type"] == "poc.expiring")
    assert (item["in_app"], item["email"], item["push"]) == (True, False, False)  # push is not a channel of this event
    assert api.get("/api/v1/notifications/preferences").json() == result.json()
    send(user.pk, "poc.expiring")
    assert emails() == []


def test_plat_f16_t08_preference_locked(user: User) -> None:
    body = {
        "preferences": [
            {"event_type": "contract.signed", "in_app": True, "email": True, "push": False},
            {"event_type": "payment.failed", "in_app": False, "email": True, "push": True},
            {"event_type": "poc.expiring", "in_app": False, "email": False, "push": False},
        ]
    }
    response = client_for(user).put("/api/v1/notifications/preferences", body, format="json")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "preference_locked" and error["details"]["event_types"] == [
        "contract.signed",
        "payment.failed",
    ]
    assert not NotificationPreference.objects.exists()  # all or nothing


@pytest.mark.parametrize(
    "body",
    [
        {"preferences": [{"event_type": "nope.x", "in_app": True, "email": True, "push": True}]},
        {"preferences": [{"event_type": "poc.expiring", "in_app": True}]},
        {"preferences": []},
        {},
    ],
)
def test_plat_f16_put_preferences_validation(user: User, body: dict[str, Any]) -> None:
    response = client_for(user).put("/api/v1/notifications/preferences", body, format="json")
    assert response.status_code == 400 and response.json()["error"]["code"] == "validation_error"


def test_plat_f16_views_are_gate_exempt() -> None:
    from crowdraise.notifications import views

    for view in (
        views.NotificationListView,
        views.UnreadCountView,
        views.MarkReadView,
        views.ReadAllView,
        views.PreferencesView,
    ):
        assert view.gate_exempt is True


def test_plat_f16_providers_are_registered() -> None:
    assert providers.modes()["email"] == "fake" and providers.modes()["push"] == "fake"


def test_plat_f16_t18b_latency_to_visible(user: User) -> None:
    import time

    started = time.perf_counter()
    send(user.pk, "artifact.ready")
    assert client_for(user).get("/api/v1/notifications/unread-count").json() == {"count": 1}
    assert time.perf_counter() - started < 2
