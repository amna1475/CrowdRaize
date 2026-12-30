# mypy: ignore-errors
"""DIST-T72 … DIST-T78: who may do what, one place that moves money, privacy, wording, the money invariant, OpenAPI."""

import json
import re
import uuid
from pathlib import Path

import pytest
from django.db import transaction
from drf_spectacular.generators import SchemaGenerator
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from openapi_spec_validator import validate
from rest_framework.test import APIClient

import crowdraise
from crowdraise import ledger
from crowdraise.audit.models import AuditLog
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, DistributionAllocation, DistributionRefund
from crowdraise.distributions.tests.support import (
    API,
    Q2,
    WHY,
    admin,
    api,
    assert_balanced,
    challenge,
    computed,
    drain,
    funded,
    hold_of,
    pnl_body,
    post,
    provider_calls,
    rows,
)
from crowdraise.events.models import OutboxEvent
from crowdraise.funding.tests.support import assert_no_forbidden_words
from crowdraise.notifications.models import Notification
from crowdraise.payments.testing import fake_payments

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

OPERATIONS = {
    ("/api/v1/startups/{startup_id}/pnl", "get"),
    ("/api/v1/startups/{startup_id}/pnl", "post"),
    ("/api/v1/pnl/{report_id}", "get"),
    ("/api/v1/admin/pnl/{report_id}/decision", "post"),
    ("/api/v1/ledger/equity/{mode}", "post"),
    ("/api/v1/distributions", "get"),
    ("/api/v1/distributions/{distribution_id}", "get"),
    ("/api/v1/distributions/{distribution_id}/approve", "post"),
    ("/api/v1/distributions/{distribution_id}/funding-link", "post"),
    ("/api/v1/distributions/{distribution_id}/allocations/{allocation_id}/challenge", "post"),
    ("/api/v1/admin/reconciliation", "get"),
}


def test_dist_t72_routes_and_roles(dcc, clock, stranger):
    dist = computed(dcc, clock)
    a, b = rows(dist)
    type(b.investor).objects.filter(pk=b.investor_id).update(full_name="Zelda Other")
    b.refresh_from_db()
    startup, report = dist.startup, dist.pnl_report
    one = f"{API}/distributions/{dist.pk}"
    gets = [f"{API}/startups/{startup.pk}/pnl", f"{API}/pnl/{report.pk}", f"{API}/distributions", one]
    posts = [
        f"{API}/startups/{startup.pk}/pnl",
        f"{API}/admin/pnl/{report.pk}/decision",
        f"{API}/ledger/equity/priced_round",
        f"{one}/approve",
        f"{one}/funding-link",
        f"{one}/allocations/{a.pk}/challenge",
    ]
    nobody = APIClient()
    for path in (*gets, f"{API}/admin/reconciliation"):
        assert nobody.get(path).status_code == 401, path
    for path in posts:
        assert nobody.post(path, {}, format="json").status_code == 401, path

    for path in (gets[0], gets[1], one):
        assert api(stranger).get(path).status_code == 404, path
    assert api(stranger).get(f"{API}/distributions").json()["results"] == []
    assert api(stranger).get(f"{API}/admin/reconciliation").status_code == 403
    body = pnl_body(Q2, 1, 1)
    for user in (a.investor, stranger):
        for path in (f"/startups/{startup.pk}/pnl", f"/distributions/{dist.pk}/approve"):
            assert post(dcc, user, path, body).status_code in (403, 404), path
        assert post(dcc, user, f"/distributions/{dist.pk}/funding-link").status_code in (403, 404)
        assert post(dcc, user, f"/admin/pnl/{report.pk}/decision", {"decision": "accept"}).status_code == 403
    assert challenge(dcc, a, user=b.investor).status_code == 404

    seen = api(a.investor).get(one).content.decode()
    for secret in (str(b.investor_id), b.investor.full_name, str(b.pk), str(b.contract_id), str(b.amount_minor)):
        assert secret not in seen


def test_dist_t73_idempotency_key_required(dcc, clock):
    dist = computed(dcc, clock)
    [a, _] = rows(dist)
    owner = dist.startup.owner
    for user, path, body in (
        (owner, f"/startups/{dist.startup_id}/pnl", pnl_body(Q2, 1, 1)),
        (owner, f"/distributions/{dist.pk}/approve", {}),
        (owner, f"/distributions/{dist.pk}/funding-link", {}),
        (a.investor, f"/distributions/{dist.pk}/allocations/{a.pk}/challenge", {"reason": WHY}),
    ):
        response = post(dcc, user, path, body, key=None)
        assert (response.status_code, response.json()["error"]["code"]) == (400, "idempotency_key_required"), path


def test_dist_t74_one_place_moves_money():
    root = Path(crowdraise.__file__).parent
    callers = {}
    for path in root.rglob("*.py"):
        name = path.relative_to(root).as_posix()
        if "/tests/" in name or name.startswith("payments/"):
            continue
        for method in re.findall(r"\.(transfer_from_platform|refund)\(", path.read_text(encoding="utf-8")):
            callers.setdefault(method, set()).add(name)
    assert callers["transfer_from_platform"] == {"distributions/batch.py"}
    assert {n for n in callers["refund"] if n.startswith("distributions/")} == {"distributions/refunds.py"}
    money = r"\.(transfer_to_connected_account|move_to_financial_account|move_from_financial_account|create_payout)\("
    for path in (root / "distributions").rglob("*.py"):
        if "tests" not in path.parts:
            assert not re.search(money, path.read_text(encoding="utf-8")), path


def test_dist_t75_t76_privacy_and_wording(dcc, clock, json_logs):
    dist = computed(dcc, clock, net=7_654_321, onboard=True, notes="Our big client Zebulon left us.")
    a = rows(dist)[0]
    challenge(dcc, a)
    funded(dcc, dist, run=True)
    with dcc(execute=True):
        payout_holds.correct(hold_of(a), amount_minor=1_000, actor=admin(["payouts"]), reason=WHY)
    drain(dcc)
    report = dist.pnl_report
    people = [a.investor, rows(dist)[1].investor, dist.startup.owner]
    private = [v for u in people for v in (u.email, u.full_name) if v]
    figures = [str(report.revenue_minor), str(report.expenses_minor), str(report.net_profit_minor), "Zebulon"]
    dist_audit = AuditLog.objects.filter(action__regex=r"^(pnl|distribution|payout|reconciliation)\.")
    assert dist_audit.exists()
    texts = [json.dumps(d) for d in dist_audit.values_list("data", flat=True)]
    texts += [json.dumps(p) for p in OutboxEvent.objects.values_list("payload", flat=True)]
    texts += [json.dumps(line) for line in json_logs]
    joined = "\n".join(texts).lower()
    for value in figures:  # the figure itself, not digits inside a duration or a timestamp
        assert not re.search(rf"(?<![0-9a-f.:-]){value.lower()}(?![0-9a-f:-])", joined), f"{value!r} leaked"
    for value in (*private, "bank_last4", "account_number", "routing_number"):
        assert value.lower() not in joined, f"{value!r} leaked"
    # T76: `api` already checks every response body
    for body, payload in Notification.objects.values_list("body", "payload"):
        assert_no_forbidden_words(f"{body} {payload}")
    assert_no_forbidden_words(json.dumps(SchemaGenerator().get_schema(request=None, public=True)))


@settings(max_examples=6, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    net=st.integers(min_value=2_000, max_value=3_000_000),
    corrected=st.integers(min_value=0, max_value=100),
    failures=st.integers(min_value=0, max_value=3),
    leave_held=st.booleans(),
)
def test_dist_t77_money_adds_up(dcc, clock, net, corrected, failures, leave_held):
    """Each example starts with an empty provider and leaves the database as it found it."""
    with transaction.atomic():
        fake_payments.reset()
        _money_adds_up(dcc, clock, net, corrected, failures, leave_held)
        transaction.set_rollback(True)


def _money_adds_up(dcc, clock, net, corrected, failures, leave_held):
    clock.move_to("2027-02-10T09:00:00Z")
    dist = computed(dcc, clock, 2, net=net, onboard=True)
    a, b = rows(dist)
    for row in (a, b):
        challenge(dcc, row)
    funded(dcc, dist)
    paid = sum(r.amount_minor for r in (a, b))
    boss = admin(["payouts"])
    if failures:
        fake_payments.fail_next("transfer_from_platform", times=failures)
    with dcc(execute=True):
        payout_holds.correct(hold_of(a), amount_minor=a.amount_minor * corrected // 100, actor=boss, reason=WHY)
        if not leave_held:
            payout_holds.release(hold_of(b), actor=boss, reason=WHY)
    drain(dcc)
    mine = DistributionAllocation.objects.filter(distribution=dist)
    sent = sum(r.amount_minor for r in mine.filter(status="sent"))
    waiting = sum(r.amount_minor for r in mine.filter(status__in=("held", "failed", "pending")))
    refunds = DistributionRefund.objects.filter(distribution=dist)
    returned = sum(r.amount_minor for r in refunds.filter(status="succeeded"))
    assert paid == sent + waiting + sum(r.amount_minor for r in refunds)
    clearing = ledger.balance(ledger.account("distribution_clearing", ("distribution", dist.pk)))
    assert clearing == paid - sent - returned
    keys = {c["idempotency_key"] for c in provider_calls("transfer_from_platform")}
    assert all(k.startswith("dist:") for k in keys)
    assert Distribution.objects.get(pk=dist.pk).status in ("completed", "partially_failed")
    assert_balanced()


def test_dist_t78_openapi():
    schema = SchemaGenerator().get_schema(request=None, public=True)
    validate(schema)
    present = {(path, verb) for path, ops in schema["paths"].items() for verb in ops if verb in ("get", "post")}
    assert OPERATIONS <= present, OPERATIONS - present
    ids = [op["operationId"] for ops in schema["paths"].values() for op in ops.values() if "operationId" in op]
    assert len(ids) == len(set(ids))

    def text(path, verb="post"):
        return json.dumps(schema["paths"][path][verb])

    for path, codes in {
        "/api/v1/startups/{startup_id}/pnl": ("pnl_period_exists", "idempotency_key_required", "not_found"),
        "/api/v1/distributions/{distribution_id}/approve": ("held_payments_disabled", "invalid_status_transition"),
        "/api/v1/distributions/{distribution_id}/funding-link": ("payment_processing", "provider_unavailable"),
        "/api/v1/distributions/{distribution_id}/allocations/{allocation_id}/challenge": (
            "already_challenged",
            "challenge_window_closed",
            "allocation_not_challengeable",
        ),
    }.items():
        for code in codes:
            assert code in text(path), (path, code)


def test_dist_t72_bad_ids_are_not_found(dcc, stranger):
    for path in ("pnl/nope", "distributions/nope", f"distributions/{uuid.uuid4()}", "startups/nope/pnl"):
        assert api(stranger).get(f"{API}/{path}").status_code == 404, path
