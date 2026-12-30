"""Finishing a distribution (DIST-F06, module rule 7, REL-2).

A distribution is `completed` when nothing is `pending` or `failed` any more; held and cancelled allocations don't
block it. In one transaction it is marked, each paid contract gets its `distribution_completed` transition, and the
founder and the paid investors are told. An allocation released and paid later is settled the same way, on its own.
"""

import logging
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from crowdraise import contracts, events
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.contracts.transitions import Actor
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation
from crowdraise.notifications import notify
from crowdraise.platform import money

logger = logging.getLogger(__name__)


def evaluate(distribution_id: UUID) -> bool:
    """Bring the distribution's status in line with its allocations. Idempotent. True when it is completed."""
    with transaction.atomic():
        distribution = Distribution.objects.select_for_update().get(pk=distribution_id)
        if distribution.status not in c.FUNDED:
            return False
        rows = list(distribution.allocations.select_for_update().order_by("created_at", "id"))
        statuses = {row.status for row in rows}
        if distribution.status != c.COMPLETED:
            if c.A_FAILED in statuses:
                _set(distribution, c.PARTIALLY_FAILED)
                return False
            if c.A_PENDING in statuses:
                _set(distribution, c.EXECUTING)
                return False
            if statuses == {c.A_CANCELLED}:  # every amount was corrected to 0 and refunded
                _set(distribution, c.CANCELLED)
                return False
            _complete(distribution, rows)
        for row in rows:
            if row.status == c.A_SENT and row.settled_at is None:
                _settle(distribution, row)
    return True


def _set(distribution: Distribution, status: str) -> None:
    if distribution.status != status:
        distribution.status = status
        distribution.save(update_fields=["status", "updated_at"])


def _complete(distribution: Distribution, rows: list[DistributionAllocation]) -> None:
    distribution.status, distribution.completed_at = c.COMPLETED, timezone.now()
    distribution.save(update_fields=["status", "completed_at", "updated_at"])
    ids = {"distribution_id": str(distribution.pk), "startup_id": str(distribution.startup_id)}
    held = sum(row.status == c.A_HELD for row in rows)
    audit.record(
        actor=None,
        action="distribution.completed",
        target_type="distribution",
        target_id=distribution.pk,
        data={**ids, "sent": sum(row.status == c.A_SENT for row in rows), "held": held},
    )
    events.emit("distribution.completed", ids, dedupe_key=f"distribution.completed:{distribution.pk}")
    body = "Your distribution was sent to your investors."
    if held:
        body = f"Your distribution is finished except for {held} payment(s) under review. They follow after the review."
    notify(
        distribution.startup.owner_id,
        "distribution.completed",
        body=body,
        payload=ids,
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.completed:{distribution.pk}",
    )
    logger.info("distributions.completed", extra=ids)


def _settle(distribution: Distribution, allocation: DistributionAllocation) -> None:
    """The contract of a paid allocation records the distribution; the investor is told."""
    contract = Contract.objects.select_for_update().get(pk=allocation.contract_id)
    if contract.status == cc.ACTIVE:
        contracts.transition(
            contract.pk,
            "distribution_completed",
            actor=Actor.system("distributions"),
            payload={"distribution_id": str(distribution.pk)},
        )
    else:  # legal only from ACTIVE; the investor still got what they earned (DIST-A20)
        audit.record(
            actor=None,
            action="distribution.transition_skipped",
            target_type="contract",
            target_id=contract.pk,
            data={"distribution_id": str(distribution.pk), "contract_status": contract.status},
        )
    allocation.settled_at = timezone.now()
    allocation.save(update_fields=["settled_at", "updated_at"])
    notify(
        allocation.investor_id,
        "distribution.completed",
        body=f"{money.format(allocation.amount_minor, distribution.currency)} from {distribution.startup.name} was "
        "sent to your payout account.",
        payload={"distribution_id": str(distribution.pk), "contract_id": str(allocation.contract_id)},
        path=f"/distributions/{distribution.pk}",
        dedupe_key=f"distribution.completed:{allocation.pk}",
    )
