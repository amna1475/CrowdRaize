"""When a distribution is complete (DIST-F06, DIST-A19, A20)."""

import logging
from typing import Any

from django.db import transaction
from django.utils import timezone

from crowdraise import events
from crowdraise.audit import services as audit
from crowdraise.contracts import constants as cc
from crowdraise.contracts import services as contracts
from crowdraise.contracts.models import Contract
from crowdraise.contracts.transitions import Actor
from crowdraise.distributions import constants as c
from crowdraise.distributions.models import Distribution, DistributionAllocation
from crowdraise.notifications import notify
from crowdraise.platform.errors import DomainError

logger = logging.getLogger(__name__)


def evaluate(distribution_id: Any) -> None:
    """Complete when no allocation is pending or failed; held and cancelled ones do not count. Safe to repeat."""
    with transaction.atomic():
        distribution = (
            Distribution.objects.select_for_update(of=("self",))
            .select_related("startup")
            .filter(pk=distribution_id)
            .first()
        )
        if distribution is None or distribution.status not in (c.EXECUTING, c.PARTIALLY_FAILED):
            return
        rows = list(distribution.allocations.order_by("created_at", "id"))
        if any(r.status in (c.PENDING, c.FAILED) for r in rows):
            status = c.PARTIALLY_FAILED if any(r.status == c.FAILED for r in rows) else c.EXECUTING
            if status != distribution.status:
                distribution.status = status
                distribution.save(update_fields=["status", "updated_at"])
            return
        _complete(distribution, [r for r in rows if r.status == c.SENT])


def _complete(distribution: Distribution, sent: list[DistributionAllocation]) -> None:
    distribution.status, distribution.completed_at = c.COMPLETED, timezone.now()
    distribution.save(update_fields=["status", "completed_at", "updated_at"])
    for row in sent:
        transition(distribution, row)
    audit.record(
        actor=None,
        action="distribution.completed",
        target_type="distribution",
        target_id=distribution.pk,
        data={"distribution_id": str(distribution.pk)},
    )
    events.emit(
        "distribution.completed",
        {"distribution_id": str(distribution.pk), "startup_id": str(distribution.startup_id)},
        dedupe_key=f"distribution.completed:{distribution.pk}",
    )
    for user_id in {distribution.startup.owner_id, *(r.investor_id for r in sent)}:
        notify(
            user_id,
            "distribution.completed",
            body=f"The distribution from {distribution.startup.name} is complete.",
            payload={"distribution_id": str(distribution.pk)},
            path=f"/distributions/{distribution.pk}",
            dedupe_key=f"distribution.completed:{distribution.pk}:{user_id}",
        )


def transition(distribution: Distribution, row: DistributionAllocation) -> None:
    """Tell the contract its distribution was paid; a contract that is not ACTIVE, or refuses, gets an audit row.

    The money has already moved, so a refusal must never undo what the caller recorded.
    """
    contract = Contract.objects.select_for_update().get(pk=row.contract_id)
    refused = ""
    if contract.status == cc.ACTIVE:
        try:
            with transaction.atomic():  # a savepoint: only the transition is undone
                contracts.transition(
                    contract.pk,
                    "distribution_completed",
                    actor=Actor.system(),
                    payload={"distribution_id": str(distribution.pk)},
                )
            return
        except DomainError as exc:
            refused = exc.code
            logger.warning("distributions.transition_refused", extra={"contract_id": str(contract.pk), "code": refused})
    audit.record(
        actor=None,
        action="distribution.transition_skipped",
        target_type="contract",
        target_id=contract.pk,
        data={"distribution_id": str(distribution.pk), "status": contract.status, "code": refused},
    )
