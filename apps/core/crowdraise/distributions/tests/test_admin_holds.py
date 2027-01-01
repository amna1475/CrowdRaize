# mypy: ignore-errors
"""The Admin payout-hold endpoints (ADMN-F11 routes): list, approve, correct."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from crowdraise.accounts.models import User
from crowdraise.audit.models import AuditLog
from crowdraise.distributions import payout_holds
from crowdraise.distributions.models import Distribution, PayoutHold
from crowdraise.platform import settings_service

from .support import (
    API,
    NOW,
    admin,
    allocation,
    api,
    at,
    computed,
    drain,
    equity,
    investors_on,
    make_investor,
    post,
    quarter,
    refreshed,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

DECIDE = "Checked the bank statements."
HOLDS = f"{API}/admin/payout-holds"


@pytest.fixture
def pair(dcc: Any) -> Any:
    distribution, (one, two) = computed(dcc)  # 50,000 and 25,000
    with at(NOW + timedelta(days=1)):
        yield distribution, one, two


@pytest.fixture
def boss() -> Any:
    return admin(["payouts"])


def hold(dcc: Any, row: Any, source: str = "investor_challenge") -> PayoutHold:
    with dcc(execute=True):
        made = payout_holds.create(
            scope="distribution_allocation", target_id=row.pk, source=source, reason="Looks far too low."
        )
    drain(dcc)
    return made


def approve(dcc: Any, user: Any, held: Any, **kw: Any):
    pk = getattr(held, "pk", held)
    return post(dcc, user, f"/admin/payout-holds/{pk}/approve", {"reason": DECIDE}, admin=True, **kw)


def correct(dcc: Any, user: Any, held: Any, amount: Any, **kw: Any):
    pk = getattr(held, "pk", held)
    body = {"amount_minor": amount, "reason": DECIDE}
    return post(dcc, user, f"/admin/payout-holds/{pk}/correct", body, admin=True, **kw)


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def test_list_shows_what_is_needed_to_decide_oldest_first(dcc: Any, pair: Any, boss: Any) -> None:
    distribution, one, two = pair
    first, second = hold(dcc, allocation(one)), hold(dcc, allocation(two), "admin")

    response = api(boss, admin=True).get(HOLDS)

    assert response.status_code == 200, response.content
    assert response.json()["next_cursor"] is None
    rows = response.json()["results"]
    assert [r["id"] for r in rows] == [str(first.pk), str(second.pk)]
    row = rows[0]
    assert row["scope"] == "distribution_allocation" and row["target_id"] == str(allocation(one).pk)
    assert (row["source"], row["status"], row["reason"]) == ("investor_challenge", "active", "Looks far too low.")
    assert (row["amount_minor"], row["original_amount_minor"], row["corrected_amount_minor"]) == (50_000, 50_000, None)
    assert row["currency"] == "USD" and row["affected_user_id"] == str(one.investor_id)
    assert row["distribution_id"] == str(distribution.pk)
    assert row["pnl_report_id"] == str(distribution.pnl_report_id) and row["flags"] == []


def test_list_shows_the_report_flags(dcc: Any, boss: Any) -> None:
    startup, _ = investors_on(dcc, [equity()])
    quarter(dcc, startup, reported_net_minor=5)

    [row] = api(boss, admin=True).get(HOLDS).json()["results"]

    assert row["source"] == "pnl_flag" and [f["code"] for f in row["flags"]] == ["net_mismatch"]


def test_list_filters_and_pages(dcc: Any, pair: Any, boss: Any) -> None:
    _, one, two = pair
    hold(dcc, allocation(one)), hold(dcc, allocation(two), "admin")
    client = api(boss, admin=True)

    def sources(query: str) -> list[str]:
        return [r["source"] for r in client.get(f"{HOLDS}?{query}").json()["results"]]

    assert sources("source=admin") == ["admin"]
    assert sources("status=released") == []
    assert sources("scope=user") == []
    page = client.get(f"{HOLDS}?limit=1").json()
    assert len(page["results"]) == 1
    assert sources(f"limit=1&cursor={page['next_cursor']}") == ["admin"]
    for bad in ("status=nope", "source=nope", "scope=nope"):
        assert code(client.get(f"{HOLDS}?{bad}")) == (400, "validation_error")


def test_only_the_payouts_area_may_use_them(dcc: Any, pair: Any) -> None:
    _, one, _ = pair
    held = hold(dcc, allocation(one))
    for user in (admin(["monitoring"]), make_investor(), one.investor):
        assert api(user, admin=True).get(HOLDS).status_code == 403
        assert approve(dcc, user, held).status_code == 403
        assert correct(dcc, user, held, 10).status_code == 403
    assert refreshed(held).status == "active"


def test_a_session_without_the_second_factor_is_refused(boss: Any) -> None:
    assert code(api(boss).get(HOLDS)) == (403, "mfa_required")


def test_approve_releases_the_hold_once(dcc: Any, pair: Any, boss: Any) -> None:
    _, one, two = pair
    held = hold(dcc, allocation(one))
    other = hold(dcc, allocation(two))

    first = approve(dcc, boss, held, key="k-1")
    again = approve(dcc, boss, held, key="k-1")

    assert first.status_code == 200, first.content
    assert (first.json()["status"], first.json()["decision_reason"]) == ("released", DECIDE)
    assert again.status_code == 200 and again["Idempotent-Replayed"] == "true"
    assert refreshed(held).decided_by == boss
    assert allocation(one).status == "pending" and allocation(two).status == "held"
    assert refreshed(other).status == "active"
    assert AuditLog.objects.filter(action="payout_hold.released").count() == 1
    assert code(approve(dcc, boss, held)) == (409, "hold_not_active")


def test_posts_need_an_idempotency_key(dcc: Any, pair: Any, boss: Any) -> None:
    held = hold(dcc, allocation(pair[1]))
    assert code(approve(dcc, boss, held, key=None)) == (400, "idempotency_key_required")
    assert code(correct(dcc, boss, held, 10, key=None)) == (400, "idempotency_key_required")


def test_bad_input_and_unknown_ids(dcc: Any, pair: Any, boss: Any) -> None:
    held = hold(dcc, allocation(pair[1]))
    for missing in (uuid4(), "nope"):
        assert code(approve(dcc, boss, missing)) == (404, "not_found")
        assert code(correct(dcc, boss, missing, 10)) == (404, "not_found")
    path = f"/admin/payout-holds/{held.pk}"
    assert code(post(dcc, boss, f"{path}/approve", {"reason": "short"}, admin=True)) == (400, "validation_error")
    for amount in (-1, "10", 1.5, None):
        assert code(correct(dcc, boss, held, amount)) == (400, "validation_error")
    assert refreshed(held).status == "active"


def test_correct_sets_the_amount(dcc: Any, pair: Any, boss: Any) -> None:
    distribution, one, _ = pair
    held = hold(dcc, allocation(one))

    response = correct(dcc, boss, held, 40_000)

    assert response.status_code == 200, response.content
    assert (response.json()["status"], response.json()["corrected_amount_minor"]) == ("corrected", 40_000)
    assert response.json()["amount_minor"] == 40_000
    assert (allocation(one).amount_minor, allocation(one).status) == (40_000, "pending")
    assert Distribution.objects.get(pk=distribution.pk).distributable_minor == 65_000


@pytest.mark.parametrize(
    ("limits", "amount", "allowed"),
    [
        ({"USD": 50_000}, 50_000, True),  # exactly the threshold is not above it
        ({"USD": 50_000}, 50_001, False),  # the new amount is above
        ({"USD": 49_999}, 10, False),  # the original amount is above
        ({"EUR": 1_000_000}, 10, False),  # no threshold for the currency: always needs a second Admin
    ],
)
def test_a_correction_above_the_dual_approval_threshold_is_refused(
    dcc: Any, pair: Any, boss: Any, limits: dict, amount: int, allowed: bool
) -> None:
    _, one, _ = pair
    held = hold(dcc, allocation(one))
    settings_service.set_many({"dual_approval_amount_minor": limits}, actor=boss, reason="Lower the limit.")

    response = correct(dcc, boss, held, amount)

    if allowed:
        assert response.status_code == 200, response.content
    else:
        assert code(response) == (409, "second_approval_required")
        assert refreshed(held).status == "active" and allocation(one).amount_minor == 50_000


def test_a_dispute_hold_is_not_settled_here(dcc: Any, pair: Any, boss: Any) -> None:
    _, one, _ = pair
    held = hold(dcc, allocation(one), "dispute")
    assert code(approve(dcc, boss, held)) == (409, "dispute_open")
    assert code(correct(dcc, boss, held, 10)) == (409, "dispute_open")
    assert refreshed(held).status == "active"


def test_a_correction_cannot_close_a_dispute_hold_beside_it(dcc: Any, pair: Any, boss: Any) -> None:
    _, one, _ = pair
    challenged = hold(dcc, allocation(one))
    disputed = hold(dcc, allocation(one), "dispute")

    assert code(correct(dcc, boss, challenged, 10)) == (409, "dispute_open")
    assert refreshed(disputed).status == "active" and allocation(one).amount_minor == 50_000
    # Releasing the other hold leaves the dispute in charge.
    assert approve(dcc, boss, challenged).status_code == 200
    assert allocation(one).status == "held" and refreshed(disputed).status == "active"


def test_a_suspension_hold_waits_until_the_account_is_reinstated(dcc: Any, pair: Any, boss: Any) -> None:
    _, one, _ = pair
    held = hold(dcc, allocation(one), "suspension")
    other = hold(dcc, allocation(one))
    User.objects.filter(pk=one.investor_id).update(status="suspended")

    assert code(approve(dcc, boss, held)) == (409, "user_suspended")
    assert code(correct(dcc, boss, other, 10)) == (409, "user_suspended")

    User.objects.filter(pk=one.investor_id).update(status="active")
    assert approve(dcc, boss, held).status_code == 200


def test_a_user_hold_can_be_approved_but_not_corrected(dcc: Any, boss: Any) -> None:
    investor = make_investor()
    held = payout_holds.create(scope="user", target_id=investor.pk, source="admin", reason="Account under review.")

    [row] = api(boss, admin=True).get(HOLDS).json()["results"]
    assert row["affected_user_id"] == str(investor.pk)
    assert (row["amount_minor"], row["currency"], row["distribution_id"], row["flags"]) == (None, None, None, [])
    assert code(correct(dcc, boss, held, 10)) == (409, "correction_not_supported")
    assert approve(dcc, boss, held).status_code == 200


def test_the_schema_lists_the_operations(boss: Any) -> None:
    schema = api(boss).get(f"{API}/schema?format=json").json()
    paths = schema["paths"]
    assert paths["/api/v1/admin/payout-holds"]["get"]["operationId"] == "admin_payout_holds_list"
    for action, operation in (("approve", "admin_payout_holds_approve"), ("correct", "admin_payout_holds_correct")):
        post_op = paths[f"/api/v1/admin/payout-holds/{{hold_id}}/{action}"]["post"]
        assert post_op["operationId"] == operation
        assert any(p["name"] == "Idempotency-Key" and p["required"] for p in post_op["parameters"])
    assert paths["/api/v1/admin/monitoring/money-retries"]["get"]["operationId"] == "admin_money_retries_list"
    confirm = paths["/api/v1/admin/monitoring/money-retries/{request_id}/confirm"]["post"]
    assert confirm["operationId"] == "admin_money_retries_confirm"
