"""Celery tasks of the distributions app."""

from celery import shared_task


@shared_task(name="distributions.process_pnl_reminders", ignore_result=True)
def process_pnl_reminders_task() -> dict[str, int]:
    """Hourly (beat): P&L due reminders (DIST-F01)."""
    from crowdraise.distributions import reminders

    return reminders.process()


@shared_task(name="distributions.refund", ignore_result=True)
def refund_task(refund_id: str) -> bool:
    """One automatic attempt to return money to a founder (DIST-F05); safe to rerun."""
    from crowdraise.distributions import funding

    return funding.execute_refund(refund_id)


@shared_task(name="distributions.run_batch", ignore_result=True)
def run_batch_task(distribution_id: str) -> dict[str, int]:
    """Send a funded distribution (DIST-F06); safe to rerun."""
    from crowdraise.distributions import batch

    return batch.run(distribution_id)


@shared_task(name="distributions.run_for_investor", ignore_result=True)
def run_for_investor_task(user_id: str) -> None:
    """An investor's payout account became active (DIST-F06)."""
    from uuid import UUID

    from crowdraise.distributions import batch

    batch.run_for_investor(UUID(user_id))


@shared_task(name="distributions.transfer_allocation", ignore_result=True)
def transfer_task(allocation_id: str) -> bool:
    """The one automatic retry of a failed transfer."""
    from crowdraise.distributions import batch

    return batch.send(allocation_id)


@shared_task(name="distributions.run_pending", ignore_result=True)
def run_pending_task() -> int:
    """Daily (beat): allocations still waiting, including holds released after completion."""
    from crowdraise.distributions import batch

    return batch.run_pending()


@shared_task(name="distributions.funding_reminders", ignore_result=True)
def funding_reminders_task() -> dict[str, int]:
    """Daily (beat): approved distributions that are still unpaid (DIST-F05)."""
    from crowdraise.distributions import funding

    return funding.process_reminders()


@shared_task(name="distributions.reconcile", ignore_result=True)
def reconcile_task() -> str:
    """Daily (beat): compare the ledger with the provider (DIST-F07)."""
    from crowdraise.distributions import reconcile

    return reconcile.run(trigger="beat").status
