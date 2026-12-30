"""Celery tasks of the distributions app."""

from uuid import UUID

from celery import shared_task


@shared_task(name="distributions.process_pnl_reminders", ignore_result=True)
def process_pnl_reminders_task() -> int:
    """Hourly (beat): P&L reminders 7 days and 1 day before a report is due (DIST-F01)."""
    from crowdraise.distributions import reminders

    return reminders.process()


@shared_task(name="distributions.funding_reminders", ignore_result=True)
def funding_reminders_task() -> int:
    """Daily (beat): approved distributions the founder has not paid (DIST-F05)."""
    from crowdraise.distributions import funding

    return funding.remind_unpaid()


@shared_task(name="distributions.run_batch", ignore_result=True)
def run_batch_task(distribution_id: str) -> dict[str, int]:
    """Send a paid distribution's waiting allocations (DIST-F06); safe to rerun."""
    from crowdraise.distributions import batch

    return batch.run(UUID(distribution_id))


@shared_task(name="distributions.send_allocation", ignore_result=True)
def send_allocation_task(allocation_id: str) -> bool:
    """The one automatic retry of a failed transfer (DIST-F06)."""
    from crowdraise.distributions import batch

    return batch.retry_scheduled(UUID(allocation_id))


@shared_task(name="distributions.run_pending", ignore_result=True)
def run_pending_task() -> int:
    """Daily at 06:00 UTC (beat): every paid distribution with something left to send (DIST-F06)."""
    from crowdraise.distributions import batch

    return batch.run_pending()


@shared_task(name="distributions.execute_refund", ignore_result=True)
def execute_refund_task(refund_id: str) -> bool:
    """One attempt to give a correction's difference back to the founder (DIST-F05)."""
    from crowdraise.distributions import refunds

    return refunds.execute(UUID(refund_id))


@shared_task(name="distributions.reconcile", ignore_result=True)
def reconcile_task() -> str:
    """Daily at 02:00 UTC (beat): compare the ledger with the provider's balances (DIST-F07)."""
    from crowdraise.distributions import reconcile

    return reconcile.run(trigger="beat").status
