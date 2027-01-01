"""Handlers of the distributions app. Each is safe to run more than once."""

from typing import Any

from django.db import transaction

from crowdraise import events
from crowdraise.events.models import OutboxEvent


def _after_commit(task: Any, *args: str) -> None:
    """Handlers run inside the dispatcher's transaction; provider calls must not (DIST-F06)."""
    transaction.on_commit(lambda: task.delay(*args))


@events.subscribe("pnl.accepted")
def compute_on_accept(event: OutboxEvent) -> None:
    _compute(event)


@events.subscribe("pnl.rejected")
def compute_after_rejection(event: OutboxEvent) -> None:
    """A rejected report no longer holds back the later periods of its series."""
    _compute(event)


def _compute(event: OutboxEvent) -> None:
    from crowdraise.distributions import computation
    from crowdraise.distributions.models import PnLReport

    report = PnLReport.objects.filter(pk=event.payload["report_id"]).first()
    if report is not None:
        computation.compute(report)


@events.subscribe("distribution.funded")
def pay_funded(event: OutboxEvent) -> None:
    from crowdraise.distributions.tasks import run_batch_task

    _after_commit(run_batch_task, str(event.payload["distribution_id"]))


@events.subscribe("payout_account.activated")
def pay_waiting_investor(event: OutboxEvent) -> None:
    from crowdraise.distributions.tasks import run_for_investor_task

    _after_commit(run_for_investor_task, str(event.payload["user_id"]))


@events.subscribe("payout.released")
def pay_released(event: OutboxEvent) -> None:
    from crowdraise.distributions.tasks import run_batch_task, run_pending_task

    distribution_id = event.payload.get("distribution_id")
    if distribution_id:
        _after_commit(run_batch_task, str(distribution_id))
    else:  # a hold on a user can block any distribution
        _after_commit(run_pending_task)
