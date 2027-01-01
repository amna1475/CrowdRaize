# mypy: ignore-errors
"""DIST security, privacy and money invariants (DIST-T72 … T78)."""

import json
import logging
import re
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, given
from hypothesis import settings as hypothesis_settings
from hypothesis import strategies as st
from rest_framework.test import APIClient

from crowdraise.audit.models import AuditLog
from crowdraise.distributions import batch, payout_holds
from crowdraise.distributions.models import DistributionRefund, PnLReport
from crowdraise.events.models import OutboxEvent
from crowdraise.funding.tests.support import assert_no_forbidden_words
from crowdraise.ledger import services as ledger
from crowdraise.ledger.models import Posting
from crowdraise.payments.state import FakeState
from crowdraise.payments.testing import fake_payments

from .support import (
    ACTIVATED,
    API,
    NOW,
    admin,
    allocation,
    api,
    at,
    body,
    computed,
    drain,
    funded,
    investors_on,
    make_founder,
    make_investor,
    post,
    quarter,
    refreshed,
)
from .test_batch import onboard_all

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

DECIDE = "Checked the bank statements."
NOTE = "SECRETNOTE about our biggest client"


def routes(distribution: Any, allocation_id: Any) -> list[tuple[str, str]]:
    report_id = distribution.pnl_report_id
    base = f"/distributions/{distribution.pk}"
    return [
        ("get", f"/startups/{distribution.startup_id}/pnl"),
        ("post", f"/startups/{distribution.startup_id}/pnl"),
        ("get", f"/pnl/{report_id}"),
        ("post", f"/admin/pnl/{report_id}/decision"),
        ("get", "/distributions"),
        ("get", base),
        ("post", f"{base}/approve"),
        ("post", f"{base}/funding-link"),
        ("post", f"{base}/allocations/{allocation_id}/challenge"),
        ("post", "/ledger/equity/distribution"),
        ("get", "/admin/reconciliation"),
    ]


VALID_BODY = {"reason": "The revenue looks wrong to me."}


def call(client: Any, method: str, path: str, **headers: Any) -> Any:
    if method == "get":
        return client.get(f"{API}{path}")
    data = body() if path.endswith("/pnl") else VALID_BODY  # well-formed, so only access decides
    return client.post(f"{API}{path}", data, format="json", **headers)


def test_dist_t72_signed_out_wrong_role_and_strangers(dcc: Any) -> None:
    distribution, (one, _) = computed(dcc)
    allocation_id = allocation(one).pk
    for method, path in routes(distribution, allocation_id):
        assert call(APIClient(), method, path).status_code == 401, path

    strangers = [make_investor(), make_founder()]
    for user in strangers:
        client = api(user)
        for method, path in routes(distribution, allocation_id):
            if path.startswith("/ledger/equity"):
                continue  # a calculator: reads nothing
            response = call(client, method, path, HTTP_IDEMPOTENCY_KEY=str(uuid4()))
            if path == "/distributions" and method == "get":
                assert response.status_code == 200 and response.json()["results"] == []
                continue
            assert response.status_code in (403, 404), (path, response.status_code)
    listed = api(one.investor).get(f"{API}/distributions/{distribution.pk}").json()
    assert len(listed["allocations"]) == 1 and "distributable_minor" not in listed


def test_dist_t73_money_posts_need_an_idempotency_key(dcc: Any) -> None:
    distribution, (one, _) = computed(dcc)
    owner = distribution.startup.owner
    base = f"/distributions/{distribution.pk}"
    cases = [
        (owner, f"/startups/{distribution.startup_id}/pnl", body()),
        (owner, f"{base}/approve", {}),
        (owner, f"{base}/funding-link", {}),
        (one.investor, f"{base}/allocations/{allocation(one).pk}/challenge", {"reason": "The revenue looks wrong."}),
    ]
    for user, path, data in cases:
        response = post(dcc, user, path, data, key=None)
        assert (response.status_code, response.json()["error"]["code"]) == (400, "idempotency_key_required"), path


def test_dist_t74_only_the_batch_and_funding_modules_move_money() -> None:
    root = Path(__file__).resolve().parents[1]
    calls = re.compile(
        r"\.(transfer_from_platform|transfer_to_connected_account|refund|create_payment_request|create_payout|"
        r"move_to_financial_account|move_from_financial_account|reverse_transfer)\("
    )
    found = {
        (path.relative_to(root).as_posix(), match)
        for path in root.rglob("*.py")
        if "tests" not in path.parts
        for match in calls.findall(path.read_text())
    }
    assert found == {
        ("batch.py", "transfer_from_platform"),
        ("funding.py", "create_payment_request"),
        ("funding.py", "refund"),
    }


def test_dist_t75_logs_audit_and_outbox_hold_no_figures_or_people(dcc: Any, caplog: Any) -> None:
    caplog.set_level(logging.DEBUG, logger="crowdraise")
    with at(ACTIVATED):
        startup, contracts = investors_on(dcc, [None, None])
    owner = startup.owner
    assert quarter(dcc, startup, net=7_654_321, notes=NOTE).status_code == 201
    from crowdraise.distributions.models import Distribution

    distribution = Distribution.objects.get(startup=startup)
    with at(NOW + timedelta(days=1)):
        onboard_all(dcc, *contracts)
        funded(dcc, distribution)

    logs = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records if r.name.startswith("crowdraise"))
    logs_of_dist = " ".join(
        f"{r.getMessage()} {r.__dict__}" for r in caplog.records if r.name.startswith("crowdraise.distributions")
    )
    audit = json.dumps(list(AuditLog.objects.values_list("data", flat=True)), default=str)
    outbox = json.dumps(list(OutboxEvent.objects.values_list("payload", flat=True)), default=str)
    people = [owner, *(c.investor for c in contracts)]
    secrets = ["7654321", "SECRETNOTE", "6789", *(u.email for u in people)]
    for text in (logs_of_dist, audit, outbox):
        for secret in secrets:
            assert secret not in text, secret
    assert NOTE not in logs


def test_dist_t76_t78_openapi_is_valid_and_says_no_forbidden_words() -> None:
    from drf_spectacular.generators import SchemaGenerator
    from drf_spectacular.validation import validate_schema

    schema = SchemaGenerator().get_schema(request=None, public=True)
    validate_schema(schema)
    found = {
        op["operationId"]: op
        for item in schema["paths"].values()
        for op in item.values()
        if op.get("tags") == ["distributions"] or op["operationId"].startswith(("pnl_", "distribution", "ledger_eq"))
    }
    wanted = {
        "pnl_list",
        "pnl_create",
        "pnl_detail",
        "admin_pnl_decision",
        "distributions_list",
        "distributions_detail",
        "distribution_allocation_challenge",
        "distribution_approve",
        "distribution_funding_link",
        "ledger_equity_calculate",
        "admin_reconciliation_list",
    }
    assert wanted <= set(found)
    for name in wanted:
        assert any(status.startswith("4") for status in found[name]["responses"]), name
    assert_no_forbidden_words(json.dumps([found[n] for n in wanted]))


@hypothesis_settings(max_examples=6, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    net=st.integers(min_value=20_000, max_value=3_000_000),
    failures=st.integers(min_value=0, max_value=4),
    corrected_to=st.one_of(st.none(), st.floats(min_value=0, max_value=1)),
    after_funding=st.booleans(),
)
def test_dist_t77_funded_is_sent_plus_held_plus_refunded(
    dcc: Any, net: int, failures: int, corrected_to: float | None, after_funding: bool
) -> None:
    # Examples share the database and the fake; only an unused failure must not carry over.
    FakeState().delete("fail", "transfer_from_platform")
    with at(NOW):
        distribution, (one, two) = computed(dcc, net=net)
    with at(NOW + timedelta(days=1)):
        onboard_all(dcc, one, two)
        row = allocation(two)
        with dcc(execute=True):
            hold = payout_holds.create(
                scope="distribution_allocation", target_id=row.pk, source="admin", reason="Please check this."
            )
        amount = None if corrected_to is None else int(row.amount_minor * corrected_to)
        if amount is not None and not after_funding:
            with dcc(execute=True):
                payout_holds.correct(hold, amount_minor=amount, actor=admin(["payouts"]), reason=DECIDE)
        if failures:
            fake_payments.fail_next("transfer_from_platform", times=failures)
        funded(dcc, distribution)
        if amount is not None and after_funding:
            with dcc(execute=True):
                payout_holds.correct(hold, amount_minor=amount, actor=admin(["payouts"]), reason=DECIDE)
            drain(dcc)
            with dcc(execute=True):
                batch.run(distribution.pk)
            drain(dcc)

    distribution = refreshed(distribution)
    clearing = ledger.account("distribution_clearing", ("distribution", distribution.pk), "USD")
    postings = Posting.objects.filter(account=clearing)
    total = {
        kind: sum(postings.filter(entry__kind=kind).values_list("amount_minor", flat=True))
        for kind in ("distribution_in", "transfer_out", "refund")
    }
    open_rows = distribution.allocations.exclude(status__in=("sent", "cancelled"))
    unsent = sum(open_rows.values_list("amount_minor", flat=True))
    refunded = sum(
        DistributionRefund.objects.filter(distribution=distribution, status="succeeded").values_list(
            "amount_minor", flat=True
        )
    )
    assert total["distribution_in"] == -total["transfer_out"] - total["refund"] + ledger.balance(clearing)
    assert -total["refund"] == refunded
    assert ledger.balance(clearing) == unsent
    assert PnLReport.objects.filter(pk=distribution.pnl_report_id).exists()
