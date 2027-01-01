# mypy: ignore-errors
# ruff: noqa: E501, S101
from datetime import timedelta

import pytest
from django.db import connection, transaction
from django.utils import timezone

from crowdraise.audit.models import AuditLog
from crowdraise.events import services as events
from crowdraise.events.models import OutboxEvent
from crowdraise.events.testing import drain
from crowdraise.notifications.catalog import CATALOG
from crowdraise.notifications.models import Notification
from crowdraise.startups import issuer
from crowdraise.startups.models import Startup
from crowdraise.startups.tests.helpers import (
    API,
    admin,
    admin_api,
    api,
    code,
    complete_pitch,
    founder,
    investor,
    new_startup,
    ready_startup,
)

pytestmark = pytest.mark.django_db(transaction=True)
GOOD = {"legal_entity_name": "HandyLoop Inc", "entity_state": "tx", "ein": "123456789"}


def _sale(sid: str, to: str = "PARTIALLY_FUNDED", **extra) -> None:  # type: ignore[no-untyped-def]
    with transaction.atomic():
        events.emit("contract.state_changed", {"startup_id": sid, "to": to, **extra})
    drain()


def test_pitch_t89_issuer_save() -> None:
    c = api(founder())
    sid = new_startup(c)
    url = f"{API}/startups/{sid}/issuer"
    assert c.patch(url, {"legal_entity_name": "HandyLoop Inc"}, format="json").status_code == 400
    for bad in ({"entity_state": "ZZ"}, {"ein": "12345"}, {"legal_entity_name": "X"}):
        r = c.patch(url, {**GOOD, **bad}, format="json")
        assert r.status_code == 400 and code(r) == "validation_error", bad
    r = c.patch(url, GOOD, format="json")
    assert r.status_code == 200 and r.json()["issuer"] == {
        "legal_entity_name": "HandyLoop Inc",
        "entity_state": "TX",
        "ein_masked": "••-•••6789",
        "ein_last4_set": True,
    }
    with connection.cursor() as cur:
        cur.execute("select ein from startups_startup where id = %s", [sid])
        assert str(cur.fetchone()[0]).startswith("v1:")
    audit = AuditLog.objects.get(action="startup.issuer_updated")
    assert "12-3456789" not in str(audit.data) and set(audit.data["fields"]) == {
        "legal_entity_name",
        "entity_state",
        "ein",
    }
    assert c.patch(url, {"entity_state": "CA"}, format="json").json()["issuer"]["entity_state"] == "CA"


def test_pitch_t90_ein_exposure(settings) -> None:  # type: ignore[no-untyped-def]
    owner, c, sid = ready_startup(settings)
    c.patch(f"{API}/startups/{sid}/issuer", GOOD, format="json")
    assert c.get(f"{API}/startups/{sid}/issuer/ein").json() == {"ein": "12-3456789"}
    assert AuditLog.objects.filter(action="startup.ein_viewed").count() == 1
    assert c.get(f"{API}/startups/{sid}").json()["issuer"]["ein_masked"] == "••-•••6789"
    Startup.objects.filter(pk=sid).update(status="published")
    inv = api(investor())
    assert "issuer" not in inv.get(f"{API}/startups/{sid}").json() and "12-3456789" not in str(
        inv.get(f"{API}/startups/{sid}/public").json()
    )
    assert inv.get(f"{API}/startups/{sid}/issuer/ein").status_code == 404
    assert api(founder()).get(f"{API}/startups/{sid}/issuer/ein").status_code == 404
    assert admin_api(admin()).get(f"{API}/startups/{sid}").json()["issuer"]["ein_masked"] == "••-•••6789"
    from crowdraise.startups.models import ProjectContext

    assert "12-3456789" not in str(ProjectContext.objects.get(startup_id=sid).content)
    assert all("12-3456789" not in str(e.payload) for e in OutboxEvent.objects.all())


def test_pitch_t91_publish_gate(settings) -> None:  # type: ignore[no-untyped-def]
    """Issuer details are optional: they never block publishing and can be saved afterwards."""
    _, c, sid = ready_startup(settings)
    assert not issuer.issuer_complete(Startup.objects.get(pk=sid))
    r = c.post(f"{API}/startups/{sid}/publish", {}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "published"
    saved = c.patch(f"{API}/startups/{sid}/issuer", GOOD, format="json")
    assert saved.status_code == 200 and saved.json()["issuer"]["ein_masked"] == "••-•••6789"
    assert issuer.issuer_complete(Startup.objects.get(pk=sid))


def test_pitch_t92_form_d_due() -> None:
    owner = founder()
    c = api(owner)
    sid = new_startup(c)
    _sale(sid, "SIGNED")
    assert Startup.objects.get(pk=sid).form_d_due_at is None
    with transaction.atomic():
        events.emit("contract.state_changed", {"to": "COOLING_OFF"})
    drain()  # no startup_id: logged and ignored
    _sale(sid, "COOLING_OFF")
    due = Startup.objects.get(pk=sid).form_d_due_at
    assert due is not None and abs((due - timezone.now()).days - 15) <= 1
    _sale(sid, "PARTIALLY_FUNDED")
    assert Startup.objects.get(pk=sid).form_d_due_at == due
    assert Notification.objects.filter(user=owner, type="form_d.reminder").count() == 1


def test_pitch_t93_reminders() -> None:
    owner = founder()
    sid = new_startup(api(owner))
    _sale(sid)
    Startup.objects.filter(pk=sid).update(form_d_due_at=timezone.now() + timedelta(days=4))
    assert issuer.send_reminders() == {"d10": 1, "overdue": 0}
    issuer.send_reminders()
    Startup.objects.filter(pk=sid).update(form_d_due_at=timezone.now() - timedelta(days=1))
    assert issuer.send_reminders()["overdue"] == 1
    issuer.send_reminders()
    drain()
    assert Notification.objects.filter(user=owner, type="form_d.reminder").count() == 3
    assert "doesn't file Form D" in Notification.objects.filter(user=owner, type="form_d.reminder").first().body  # type: ignore[union-attr]
    assert CATALOG["form_d.reminder"].mandatory and CATALOG["form_d.reminder"].channels == {"in_app", "email"}
    Startup.objects.filter(pk=sid).update(form_d_filed_at=timezone.now())
    assert issuer.send_reminders() == {"d10": 0, "overdue": 0}


def test_pitch_t94_record_form_d() -> None:
    owner = founder()
    c = api(owner)
    sid = new_startup(c)
    url = f"{API}/startups/{sid}/form-d"
    r = c.post(url, {"reference": "0001234", "filed_at": "2026-01-01"}, format="json")
    assert r.status_code == 409 and code(r) == "form_d_not_due"
    _sale(sid)
    assert c.post(url, {"reference": "0001234", "filed_at": "2999-01-01"}, format="json").status_code == 400
    r = c.post(url, {"reference": "0001234", "filed_at": "2026-01-01"}, format="json")
    assert r.status_code == 200 and r.json()["form_d"]["reference"] == "0001234"
    assert "0001234" not in str(AuditLog.objects.get(action="startup.form_d_recorded").data)
    assert (
        c.post(url, {"reference": "0009999", "filed_at": "2026-01-02"}, format="json").json()["form_d"]["reference"]
        == "0009999"
    )


def test_pitch_t95_beat_entry() -> None:
    from celery.schedules import crontab

    from config.celery import app

    app.loader.import_default_modules()
    entry = next(e for e in app.conf.beat_schedule.values() if e["task"] == "startups.form_d_reminders")
    assert entry["schedule"] == crontab(hour=9, minute=0) and entry["task"] in app.tasks
    assert complete_pitch is not None
