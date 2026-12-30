"""Event handlers of the distributions app (discovered by `events` at start-up). Handlers are idempotent."""

from uuid import UUID

from crowdraise import events
from crowdraise.events.models import OutboxEvent


@events.subscribe("pnl.accepted")
def compute_accepted(event: OutboxEvent) -> None:
    """DIST-F03: an accepted report is worked out."""
    _compute(event)


@events.subscribe("pnl.rejected")
def compute_waiting(event: OutboxEvent) -> None:
    """DIST-F03: later reports of the series no longer wait for the rejected one."""
    _compute(event)


def _compute(event: OutboxEvent) -> None:
    from crowdraise.distributions import services
    from crowdraise.distributions.models import PnLReport

    report = PnLReport.objects.filter(pk=UUID(str(event.payload["report_id"]))).first()
    if report is not None:
        services.compute(report)


@events.subscribe("distribution.funded")
def send_funded(event: OutboxEvent) -> None:
    """DIST-F06: the founder's money arrived."""
    from crowdraise.distributions import batch

    batch.enqueue(UUID(str(event.payload["distribution_id"])))


@events.subscribe("payout.released")
def send_released(event: OutboxEvent) -> None:
    """DIST-F06: a held payment may go now. Holds on people or releases have no distribution."""
    _send_after_review(event)


@events.subscribe("payout.corrected")
def send_corrected(event: OutboxEvent) -> None:
    """DIST-F06: a corrected payment may go now, or was the last one open."""
    _send_after_review(event)


def _send_after_review(event: OutboxEvent) -> None:
    from crowdraise.distributions import batch
    from crowdraise.distributions import constants as c

    if event.payload.get("distribution_id"):
        batch.enqueue(UUID(str(event.payload["distribution_id"])))
    elif event.payload.get("scope") == c.SCOPE_USER:
        batch.run_pending(UUID(str(event.payload["target_id"])))


@events.subscribe("payout_account.activated")
def send_waiting(event: OutboxEvent) -> None:
    """DIST-F06: money that waited for this investor's payout account."""
    from crowdraise.distributions import batch

    batch.run_pending(UUID(str(event.payload["user_id"])))


@events.subscribe("user.status_changed")
def send_to_reinstated(event: OutboxEvent) -> None:
    """DIST-F06: an investor who is active again gets what waited."""
    from crowdraise.accounts.models import UserStatus
    from crowdraise.distributions import batch

    if event.payload.get("to") == UserStatus.ACTIVE:
        batch.run_pending(UUID(str(event.payload["user_id"])))
