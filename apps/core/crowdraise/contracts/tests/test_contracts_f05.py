from typing import Any
from uuid import uuid4

import pytest

from crowdraise.auth.tests.factories import UserFactory
from crowdraise.contracts import services
from crowdraise.contracts.models import Contract
from crowdraise.contracts.tests.helpers import API, agreed_deal, client_for
from crowdraise.disputes import has_open_contract_dispute

pytestmark = pytest.mark.django_db
REASON = "Please review the agreed payment terms."


def test_cntr_f05_raise_freeze_and_visibility() -> None:
    c = services.create_from_deal(agreed_deal(), actor=None)
    Contract.objects.filter(pk=c.pk).update(status="ACTIVE")
    api = client_for(c.founder)
    body = dict(subject_type="contract", subject_id=str(c.pk), reason=REASON, kind="fraud_report")

    def post(key: str) -> Any:
        return api.post(API + "/disputes", body, format="json", HTTP_IDEMPOTENCY_KEY=key)

    key = str(uuid4())
    result = post(key)
    assert result.status_code == 201, result.content
    assert post(key).json() == result.json()
    assert post(str(uuid4())).status_code == 409
    c.refresh_from_db()
    assert c.status == "DISPUTED" and has_open_contract_dispute(c.pk)
    pk = result.json()["id"]
    url = API + "/disputes/" + pk
    assert "ai_summary" not in result.json()
    assert client_for(c.investor).get(url).json() == result.json()
    assert client_for(UserFactory()).get(url).status_code == 404
    assert api.get(f"{API}/contracts/{c.pk}").json()["open_dispute"]["id"] == pk


def send(user: Any, path: str, **data: Any) -> Any:
    return client_for(user).post(
        API + path, {"reason": REASON, **data}, format="json", HTTP_IDEMPOTENCY_KEY=str(uuid4())
    )


def test_cntr_f05_withdraw_notifications_and_access() -> None:
    from datetime import timedelta

    from django.utils import timezone

    from crowdraise.auth.tests.factories import AdminFactory
    from crowdraise.events.models import OutboxEvent
    from crowdraise.files.models import Document
    from crowdraise.files.services import get_for_user
    from crowdraise.platform.errors import DomainError

    admin = AdminFactory(permissions=["disputes"])
    observer = AdminFactory(permissions=["contracts"])
    c = services.create_from_deal(agreed_deal(), actor=None)
    path = f"/contracts/{c.pk}/withdraw"
    Contract.objects.filter(pk=c.pk).update(
        status="COOLING_OFF", cooling_off_ends_at=timezone.now() - timedelta(seconds=1)
    )
    assert send(c.investor, path).status_code == 422
    Contract.objects.filter(pk=c.pk).update(cooling_off_ends_at=timezone.now() + timedelta(days=1))
    assert send(c.founder, path).status_code == 403
    assert send(UserFactory(), path).status_code == 404
    assert client_for(c.investor).post(API + path, {"reason": REASON}, format="json").status_code == 400
    doc = Document.objects.create(
        owner=c.investor, kind="other", upload_status="uploaded", filename="proof.pdf", size=1, s3_key=str(uuid4())
    )
    evidence = [str(doc.pk)]
    assert send(c.investor, path, evidence=evidence).status_code == 409
    doc.scan_status = "clean"
    doc.save()
    api = client_for(c.investor)
    key = str(uuid4())
    payload = {"reason": REASON, "evidence": evidence}
    result = api.post(API + path, payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
    replay = api.post(API + path, payload, format="json", HTTP_IDEMPOTENCY_KEY=key)
    assert replay.status_code == 201 and replay.json() == result.json()
    assert result.status_code == 201, result.content
    d = result.json()
    assert (d["kind"], d["requested_outcome"]) == ("cooling_off_cancellation", "refund")
    assert send(c.investor, path).status_code == 409
    for user in (c.founder, c.investor, admin, observer):
        api = client_for(user, mfa=user in (admin, observer))
        assert api.get(f"{API}/contracts/{c.pk}/disputes").json()["results"] == [d]
        assert api.get(API + "/disputes/" + d["id"]).json() == d
    download = f"{API}/files/{doc.pk}/download"
    assert client_for(c.founder).get(download).status_code == 200
    assert client_for(UserFactory()).get(download).status_code == 404
    assert get_for_user(doc.pk, c.founder) == get_for_user(doc.pk, admin) == doc
    with pytest.raises(DomainError, match="Not found"):
        get_for_user(doc.pk, observer)
    notices = list(OutboxEvent.objects.filter(type="notification.requested").values_list("payload", flat=True))
    for event, users in [("contract.state_changed", [c.founder, c.investor]), ("dispute.raised", [c.founder, admin])]:
        assert sorted(n["user_id"] for n in notices if n["event_type"] == event) == sorted(str(u.pk) for u in users)
    assert REASON not in str(notices)
    c.startup.slug = "first-startup"
    c.startup.save(update_fields=["slug"])
    other = services.create_from_deal(agreed_deal(founder=c.founder), actor=None)
    Contract.objects.filter(pk=other.pk).update(status="ACTIVE")
    args = dict(subject_type="contract", subject_id=str(other.pk), evidence=evidence)
    assert send(other.investor, "/disputes", **args).status_code == 404
    assert send(other.founder, "/disputes", **args).status_code == 400


def test_cntr_f05_windows_and_subject_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    from crowdraise.disputes import registry
    from crowdraise.disputes.models import Dispute

    c = services.create_from_deal(agreed_deal(), actor=None)

    def submit(subject: str) -> Any:
        return send(c.founder, "/disputes", subject_type=subject, subject_id=str(c.pk))

    assert submit("contract").json()["error"]["code"] == "dispute_window_closed"
    # MILE-F10 registers `milestone`; `purchase` stays unregistered until MKT.
    assert submit("purchase").json()["error"]["code"] == "subject_type_unavailable"
    monkeypatch.setattr(registry, "_subjects", registry._subjects.copy())
    registry._subjects.pop("payout", None)  # DIST-F04 registers it; this test plugs in its own
    frozen: list[Any] = []

    def resolve(pk: Any, user: Any) -> registry.SubjectContext:
        return registry.SubjectContext(None, None, c.investor_id, 125, "USD", True, None, False)

    def freeze(d: Dispute) -> None:
        frozen.append(d.pk)
        if len(frozen) == 1:
            raise ValueError("freeze failed")

    registry.register_subject("payout", resolve=resolve, freeze=freeze)
    from crowdraise.disputes.services import raise_

    with pytest.raises(ValueError, match="freeze failed"):
        raise_(subject_type="payout", subject_id=c.pk, raised_by=c.founder, reason=REASON)
    assert not Dispute.objects.exists()
    assert submit("payout").json()["id"] == str(frozen[-1])
    c.refresh_from_db()
    assert c.status == "DRAFT"
