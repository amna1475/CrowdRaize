# mypy: ignore-errors
"""DIST-T65 … DIST-T71: the nightly comparison with the provider (F07)."""

from datetime import date, timedelta

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from crowdraise import ledger
from crowdraise.distributions.models import ReconciliationRun
from crowdraise.distributions.tests.support import (
    API,
    ONE,
    admin,
    api,
    code,
    computed,
    drain,
    entitled_contract,
    funded,
    notifications_for,
    onboarded,
    reconciled,
    released,
    rows,
    startup_of,
    terms,
)
from crowdraise.funding.tests.support import held_payment, make_contract, pay, phase, terminate
from crowdraise.milestones.models import Payout
from crowdraise.payments.testing import fake_payments

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fund_env")]


def _later(clock, minutes=20):
    """Past the 15 minutes in which a moving balance is not judged."""
    clock.move_to(timezone.now() + timedelta(minutes=minutes))


def _ok(dcc, clock):
    _later(clock)
    run = reconciled(dcc)
    assert (run.status, run.mismatches, run.skipped) == ("ok", [], 0), run.mismatches
    assert run.checked >= 2
    return run


def test_dist_t65_full_journey(dcc, clock):
    boss = admin(["monitoring"])
    dist = computed(dcc, clock, onboard=True)
    contract = rows(dist)[0].contract
    onboarded(dcc, contract.founder)
    released(dcc, contract, 1)
    funded(dcc, dist, run=True)
    for payout in Payout.objects.all():
        with dcc(execute=True):
            fake_payments.simulate_payout_paid(payout.provider_ref)
    drain(dcc)
    _ok(dcc, clock)
    assert not notifications_for(boss, "reconciliation.mismatch").exists()


def test_dist_t66_move_in_pending(dcc, clock):
    fake_payments.fail_next("move_to_financial_account", times=9)
    contract = make_contract(dcc, terms())
    pay(dcc, contract)
    assert fake_payments and held_payment(contract)
    _ok(dcc, clock)


def test_dist_t66_release_posted_not_transferred(dcc, clock):
    contract = entitled_contract(dcc, startup_of())
    released(dcc, contract, 1)  # the founder has no payout account
    _ok(dcc, clock)


def test_dist_t66_fee_not_moved_and_payout_not_confirmed(dcc, clock):
    contract = entitled_contract(dcc, startup_of())
    onboarded(dcc, contract.founder)
    fake_payments.fail_next("move_from_financial_account", times=9)
    released(dcc, contract, 1)
    _ok(dcc, clock)


def test_dist_t66_refund_return_and_unmatched(dcc, clock):
    ended = make_contract(dcc, terms())
    pay(dcc, ended)
    terminate(dcc, ended, admin(["contracts"]))
    returned = make_contract(dcc, terms(), fee_rates=ONE)
    pay(dcc, returned)
    with dcc(execute=True):
        fake_payments.simulate_ach_return(phase(returned).payment_request_ref)
    drain(dcc)
    _ok(dcc, clock)


def test_dist_t66_parked_payment(dcc, clock):
    from crowdraise.distributions.models import Distribution

    dist = computed(dcc, clock)
    from crowdraise.distributions.tests.support import approve

    approve(dcc, dist)
    dist.refresh_from_db()
    Distribution.objects.filter(pk=dist.pk).update(funding_provider_ref="pr_newer")
    with dcc(execute=True):
        fake_payments.simulate_success(dist.funding_provider_ref)
    drain(dcc)
    _ok(dcc, clock)


def test_dist_t67_one_cent(dcc, clock):
    boss, other = admin(["monitoring"]), admin(["payouts"])
    contract = entitled_contract(dcc, startup_of())
    _ok(dcc, clock)
    account = held_payment(contract).financial_account_id
    fake_payments.inject_balance_error(account, 1)
    run = reconciled(dcc)
    held = ledger.balance(ledger.account("held_payments", ("contract", contract.pk)))
    assert run.status == "mismatches"
    assert run.mismatches == [{"account": account, "ledger_minor": held, "provider_minor": held + 1}]
    fake_payments.inject_balance_error(account, -1)
    fake_payments.inject_balance_error("USD", -1)
    [row] = reconciled(dcc).mismatches
    assert row["account"] == "platform:USD" and row["provider_minor"] == row["ledger_minor"] - 1
    notes = notifications_for(boss, "reconciliation.mismatch")
    assert notes.count() == 2 and all(n.body.startswith("1 balance") for n in notes)
    assert not notifications_for(other, "reconciliation.mismatch").exists()


def test_dist_t68_provider_error(dcc, clock):
    for _ in range(2):
        entitled_contract(dcc, startup_of())
    _later(clock)
    fake_payments.fail_next("financial_account_balance", error="timeout")
    run = reconciled(dcc)
    assert run.status == "mismatches" and run.checked == 3
    [row] = run.mismatches
    assert row["error"] == "timeout" and row["account"].startswith("fa_")


def test_dist_t69_recent_movement(dcc, clock):
    contract = entitled_contract(dcc, startup_of())
    _later(clock, 5)
    fake_payments.inject_balance_error(held_payment(contract).financial_account_id, 5)
    fake_payments.inject_balance_error("USD", 5)
    run = reconciled(dcc)
    assert (run.status, run.skipped) == ("ok", 2)


def test_dist_t70_rerun_and_command(dcc, clock, capsys):
    entitled_contract(dcc, startup_of())
    _later(clock)
    call_command("reconcile", "--date", "2027-02-10")
    call_command("reconcile", "--date", "2027-02-10")
    assert ReconciliationRun.objects.filter(run_date=date(2027, 2, 10), trigger="command").count() == 2
    assert "ok: checked=2" in capsys.readouterr().out
    fake_payments.inject_balance_error("USD", 1)
    with pytest.raises(CommandError, match="1 mismatches"):
        call_command("reconcile")


def test_dist_t71_admin_list(dcc, clock):
    entitled_contract(dcc, startup_of())
    _later(clock)
    first = reconciled(dcc)
    clock.move_to(timezone.now() + timedelta(days=1))
    second = reconciled(dcc)
    path = f"{API}/admin/reconciliation"
    body = api(admin(["monitoring"]), admin=True).get(path).json()
    assert [r["id"] for r in body["results"]] == [str(second.pk), str(first.pk)]
    one = api(admin(["monitoring"]), admin=True).get(f"{path}?date={first.run_date}").json()
    assert [r["id"] for r in one["results"]] == [str(first.pk)]
    assert code(api(admin(["payouts"]), admin=True).get(path)) == (403, "forbidden_role")
    assert code(api(admin(["monitoring"]), admin=True).get(f"{path}?date=x")) == (400, "validation_error")
