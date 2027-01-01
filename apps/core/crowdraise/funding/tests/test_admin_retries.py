# mypy: ignore-errors
"""The Admin money-retry endpoints (ADMN-F14 routes): list and confirm, for every ref type that opens a request."""

from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest

from crowdraise.distributions import payout_holds
from crowdraise.distributions.tests.support import NOW, allocation, at, computed, funded
from crowdraise.funding import retries
from crowdraise.funding.models import MoneyRetryRequest, Refund, TreasuryMove
from crowdraise.funding.tests.support import make_contract, terminate
from crowdraise.milestones import outcomes
from crowdraise.milestones.models import Payout, Release
from crowdraise.milestones.tests.support import (
    active_contract,
    approve,
    onboarded,
    raise_dispute,
    released,
    set_applying,
    submitted,
    terms,
    to_active,
)
from crowdraise.milestones.tests.support import (
    admin as make_admin,
)
from crowdraise.payments.testing import fake_payments

from .support import api, drain, pay

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

API = "/api/v1"
RETRIES = f"{API}/admin/monitoring/money-retries"
CONFIRM = "Bank confirmed the account is open again."


def fail(method: str, times: int = 2) -> None:
    fake_payments.fail_next(method, times=times)


@pytest.fixture
def boss() -> Any:
    return make_admin(["monitoring"])


def release_of(contract: Any) -> Release:
    return Release.objects.get(contract=contract)


def failed_release(dcc: Any, method: str) -> Release:
    contract = active_contract(dcc)
    fail(method)
    released(dcc, contract, 1)
    return release_of(contract)


def treasury_move(dcc: Any) -> int:
    contract = make_contract(dcc, terms())
    fail("move_to_financial_account")
    pay(dcc, contract)
    contract = to_active(dcc, contract)
    onboarded(dcc, contract.founder)
    m = submitted(dcc, contract)
    assert approve(dcc, m).status_code == 200
    return TreasuryMove.objects.get(contract=contract).amount_minor


def refund(dcc: Any) -> int:
    contract = make_contract(dcc)
    pay(dcc, contract)
    fail("refund")
    terminate(dcc, contract, make_admin(["contracts"]))
    return Refund.objects.get(contract=contract).amount_minor


def release_transfer(dcc: Any) -> int:
    return failed_release(dcc, "transfer_to_connected_account").net_minor


def release_fee_move(dcc: Any) -> int:
    return failed_release(dcc, "move_from_financial_account").fee_minor


def payout(dcc: Any) -> int:
    release = failed_release(dcc, "create_payout")
    return Payout.objects.get(release=release).amount_minor


def dispute(dcc: Any) -> int:
    contract = active_contract(dcc, onboard=False)
    released(dcc, contract, 1)  # posted; the transfer waits for the founder's payout account
    release = release_of(contract)
    case = raise_dispute(dcc, "release", release, contract.investor)
    onboarded(dcc, contract.founder)
    case = set_applying(case, "refund")
    fail("reverse_transfer")
    with pytest.raises(outcomes.OutcomePending), dcc(execute=True):
        outcomes.apply_outcome(release.milestone, "refund", None, case)
    drain(dcc)
    return release.gross_minor


def distribution_allocation(dcc: Any) -> int:
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        for contract in (one, two):
            onboarded(dcc, contract.investor)
        fail("transfer_from_platform", 3)  # both first tries, then one retry
        funded(dcc, distribution)
    return distribution.allocations.get(status="failed").amount_minor


def distribution_refund(dcc: Any) -> int:
    distribution, (one, _) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        funded(dcc, distribution)
        fail("refund")
        row = allocation(one)
        reason = "Looks far too low."
        with dcc(execute=True):
            held = payout_holds.create(scope="distribution_allocation", target_id=row.pk, source="admin", reason=reason)
            payout_holds.correct(held, amount_minor=40_000, actor=make_admin(["payouts"]), reason=CONFIRM)
        drain(dcc)
    return 10_000


SCENARIOS = [
    treasury_move,
    refund,
    release_transfer,
    release_fee_move,
    payout,
    dispute,
    distribution_allocation,
    distribution_refund,
]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[f.__name__ for f in SCENARIOS])
def test_every_ref_type_is_listed_with_its_amount_and_confirmed(dcc: Any, boss: Any, scenario: Any) -> None:
    expected = scenario(dcc)
    client = api(boss, admin=True)

    [row] = client.get(RETRIES).json()["results"]

    assert row["ref_type"] == scenario.__name__ and row["status"] == "awaiting_confirmation"
    assert (row["amount_minor"], row["currency"]) == (expected, "USD")
    assert row["label"]
    # A top-level `error` key means "this request failed" everywhere else in the API.
    assert row["last_error"] and "error" not in row

    with dcc(execute=True):
        response = confirm(client, row["id"], expected)
    drain(dcc)

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["succeeded"], body["follow_up_id"]) == ("retried", True, None)
    assert client.get(RETRIES).json()["results"] == []


def confirm(client: Any, request_id: Any, amount: Any, *, key: str | None = "new", reason: str = CONFIRM):
    headers = {} if key is None else {"HTTP_IDEMPOTENCY_KEY": str(uuid4()) if key == "new" else key}
    body = {"reason": reason, "amount_minor": amount}
    return client.post(f"{RETRIES}/{request_id}/confirm", body, format="json", **headers)


def code(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


@pytest.fixture
def waiting(dcc: Any) -> Any:
    amount = payout(dcc)
    return MoneyRetryRequest.objects.get(), amount


def payout_calls() -> int:
    from crowdraise.payments.state import FakeState

    return len([c for c in FakeState().items("calls") if c["method"] == "create_payout"])


def test_a_failed_attempt_opens_a_new_request(dcc: Any, boss: Any, waiting: Any) -> None:
    request, amount = waiting
    fail("create_payout", 1)
    with dcc(execute=True):
        response = confirm(api(boss, admin=True), request.pk, amount)
    drain(dcc)

    body = response.json()
    assert response.status_code == 200 and body["succeeded"] is False
    follow_up = MoneyRetryRequest.objects.get(status="awaiting_confirmation")
    assert body["follow_up_id"] == str(follow_up.pk)


def test_the_typed_amount_must_match(dcc: Any, boss: Any, waiting: Any) -> None:
    request, amount = waiting
    before = payout_calls()

    response = confirm(api(boss, admin=True), request.pk, amount - 1)

    assert code(response) == (409, "amount_mismatch")
    request.refresh_from_db()
    assert request.status == "awaiting_confirmation" and payout_calls() == before


def test_a_replayed_confirm_makes_one_attempt(dcc: Any, boss: Any, waiting: Any) -> None:
    request, amount = waiting
    client = api(boss, admin=True)
    before = payout_calls()

    with dcc(execute=True):
        first = confirm(client, request.pk, amount, key="k-1")
        again = confirm(client, request.pk, amount, key="k-1")
    drain(dcc)

    assert first.status_code == again.status_code == 200
    assert again["Idempotent-Replayed"] == "true" and again.json() == first.json()
    assert payout_calls() == before + 1
    assert code(confirm(client, request.pk, amount)) == (409, "retry_not_open")


def test_confirm_input_is_checked(boss: Any, waiting: Any) -> None:
    request, amount = waiting
    client = api(boss, admin=True)
    assert code(confirm(client, request.pk, amount, key=None)) == (400, "idempotency_key_required")
    assert code(confirm(client, request.pk, str(amount))) == (400, "validation_error")
    assert code(confirm(client, request.pk, amount, reason="short")) == (400, "validation_error")
    for missing in (uuid4(), "nope"):
        assert code(confirm(client, missing, amount)) == (404, "not_found")
    assert code(client.get(f"{RETRIES}?status=nope")) == (400, "validation_error")
    request.refresh_from_db()
    assert request.status == "awaiting_confirmation"


def test_only_the_monitoring_area_may_use_them(waiting: Any) -> None:
    request, amount = waiting
    for user in (make_admin(["payouts"]), request and Payout.objects.get().recipient):
        client = api(user, admin=True)
        assert client.get(RETRIES).status_code == 403
        assert confirm(client, request.pk, amount).status_code == 403
    request.refresh_from_db()
    assert request.status == "awaiting_confirmation"


def test_a_cancelled_request_is_listed_by_status_only(boss: Any, waiting: Any) -> None:
    request, _ = waiting
    retries.cancel_open(request.kind, request.ref_id)
    client = api(boss, admin=True)
    assert client.get(RETRIES).json()["results"] == []
    [row] = client.get(f"{RETRIES}?status=cancelled").json()["results"]
    assert row["id"] == str(request.pk)
