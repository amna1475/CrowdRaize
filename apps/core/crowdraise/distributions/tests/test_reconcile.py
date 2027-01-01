# mypy: ignore-errors
"""DIST-F07: daily reconciliation (DIST-T65 … T71)."""

from datetime import timedelta
from typing import Any

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from crowdraise.distributions import reconcile
from crowdraise.distributions.models import ReconciliationRun
from crowdraise.events.models import OutboxEvent
from crowdraise.funding.models import HeldPayment, TreasuryMove
from crowdraise.funding.tests.support import make_contract, pay
from crowdraise.milestones.models import Payout, Release
from crowdraise.milestones.tests.support import active_contract, released, terms
from crowdraise.payments.testing import fake_payments

from .support import NOW, admin, api, at, computed, drain, funded, notifications_for
from .test_batch import onboard_all

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]

URL = "/api/v1/admin/reconciliation"


@pytest.fixture
def journey(dcc: Any) -> Any:
    """Two funded contracts and a paid distribution; yields when everything is older than the grace period."""
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        onboard_all(dcc, one, two)
        funded(dcc, distribution)
    with at(NOW + timedelta(days=2)):
        yield distribution, one, two


def account_of(contract: Any) -> str:
    return HeldPayment.objects.get(contract=contract).financial_account_id


def run(dcc: Any) -> ReconciliationRun:
    with dcc(execute=True):
        row = reconcile.run()
    drain(dcc)
    return row


def test_dist_t65_a_full_journey_reconciles(dcc: Any, journey: Any) -> None:
    row = run(dcc)
    assert (row.status, row.mismatches, row.skipped) == ("ok", [], 0)
    assert row.checked == 3  # two financial accounts and the platform
    assert not OutboxEvent.objects.filter(type="reconciliation.mismatch").exists()
    for payout in Payout.objects.filter(source="distribution"):
        with dcc(execute=True):
            fake_payments.simulate_payout_paid(payout.provider_ref)
        drain(dcc)
    with at(NOW + timedelta(days=3)):
        assert run(dcc).status == "ok"


def test_dist_t67_one_cent_off_is_reported_and_alerts(dcc: Any, journey: Any) -> None:
    _, one, _ = journey
    watcher, other = admin(["monitoring"]), admin(["payouts"])
    fake_payments.inject_balance_error(account_of(one), 1)
    row = run(dcc)
    assert row.status == "mismatches" and len(row.mismatches) == 1
    found = row.mismatches[0]
    assert found["account"] == account_of(one) and found["provider_minor"] - found["ledger_minor"] == 1
    assert len(notifications_for(watcher, "reconciliation.mismatch")) == 1
    assert not notifications_for(other, "reconciliation.mismatch")
    assert OutboxEvent.objects.get(type="reconciliation.mismatch").payload == {"run_id": str(row.pk), "count": 1}

    fake_payments.inject_balance_error(account_of(one), -1)
    fake_payments.inject_balance_error("platform", -1)
    row = run(dcc)
    assert [m["account"] for m in row.mismatches] == ["platform:USD"]
    assert row.mismatches[0]["ledger_minor"] - row.mismatches[0]["provider_minor"] == 1


def test_dist_t68_a_provider_error_is_recorded_and_the_rest_checked(dcc: Any, journey: Any) -> None:
    fake_payments.fail_next("financial_account_balance", times=1)
    row = run(dcc)
    assert row.status == "mismatches" and row.checked == 2
    assert len(row.mismatches) == 1 and "error" in row.mismatches[0]


def test_dist_t69_recent_movement_is_skipped(dcc: Any) -> None:
    distribution, (one, two) = computed(dcc)
    with at(NOW + timedelta(days=1)):
        funded(dcc, distribution)
    with at(NOW + timedelta(days=1, minutes=5)):
        row = run(dcc)
    assert (row.status, row.checked, row.skipped) == ("ok", 0, 3)  # the funding touched both contracts


def test_dist_t70_reruns_and_command_exit_codes(dcc: Any, journey: Any, capsys: Any) -> None:
    _, one, _ = journey
    call_command("reconcile")
    call_command("reconcile", "--date", "2027-04-12")
    assert ReconciliationRun.objects.count() == 2
    assert "ok" in capsys.readouterr().out
    fake_payments.inject_balance_error(account_of(one), 1)
    with pytest.raises(CommandError) as raised:
        call_command("reconcile")
    assert raised.value.returncode == 1


def test_dist_t71_admin_list(dcc: Any, journey: Any) -> None:
    run(dcc)
    with at(NOW + timedelta(days=3)):
        second = run(dcc)
        watcher = admin(["monitoring"])
        response = api(watcher, admin=True).get(URL)
        assert response.status_code == 200, response.content
        rows = response.json()["results"]
        assert len(rows) == 2 and rows[0]["id"] == str(second.pk)
        by_date = api(watcher, admin=True).get(URL, {"date": str(second.run_date)}).json()["results"]
        assert [r["id"] for r in by_date] == [str(second.pk)]
        assert api(watcher, admin=True).get(URL, {"date": "yesterday"}).status_code == 400
        refused = api(admin(["payouts"]), admin=True).get(URL)
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "forbidden_role"


def later_ok(dcc: Any) -> None:
    """Past the grace period everything must still add up."""
    with at(timezone.now() + timedelta(hours=1)):
        row = run(dcc)
    assert (row.status, row.mismatches, row.skipped) == ("ok", [], 0)


def test_dist_t66_a_pending_treasury_move(dcc: Any) -> None:
    fake_payments.fail_next("move_to_financial_account", times=2)
    contract = make_contract(dcc, terms())
    pay(dcc, contract)
    assert TreasuryMove.objects.get().status == "failed"
    later_ok(dcc)


@pytest.mark.parametrize(
    "broken",
    ["no_account", "transfer_to_connected_account", "move_from_financial_account", "create_payout", None],
)
def test_dist_t66_a_release_at_every_step(dcc: Any, broken: str | None) -> None:
    """Posted but not transferred, fee not moved, payout not sent, payout not confirmed."""
    contract = active_contract(dcc, onboard=broken != "no_account")
    if broken not in (None, "no_account"):
        fake_payments.fail_next(broken, times=2)
    released(dcc, contract)
    release = Release.objects.get()
    assert release.journal_entry_id
    if broken == "no_account":
        assert not release.transfer_ref
    later_ok(dcc)
    if broken is None:
        with dcc(execute=True):
            fake_payments.simulate_payout_paid(Payout.objects.get().provider_ref)
        drain(dcc)
        later_ok(dcc)
