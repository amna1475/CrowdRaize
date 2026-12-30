"""Payment webhook pipeline (FUND-F05): verify, store once, route to the module that owns the money.

`payment_request.*` events go to the handler registered for their `data.metadata.kind` (`funding` here; MKT adds
`purchase`). Other types go to the handler registered for the longest matching type prefix (`refund.`, `transfer.`,
`payout.`; F09, MILE, DIST). Handlers run inside the request transaction, so a raised exception undoes everything,
the `PaymentEvent` row included, and the provider retries.
"""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from crowdraise.ledger.models import JournalEntry
from crowdraise.payments.models import PaymentEvent
from crowdraise.payments.types import ProviderEvent
from crowdraise.platform import providers

logger = logging.getLogger(__name__)

PAYMENT_REQUEST_PREFIX = "payment_request."


@dataclass(frozen=True)
class HandlerResult:
    result: str
    applied: bool
    unmatched_reason: str = ""
    contract_id: UUID | None = None
    phase_id: UUID | None = None
    entry: JournalEntry | None = None


Handler = Callable[[ProviderEvent, PaymentEvent], HandlerResult]
_kinds: dict[str, Handler] = {}
_types: dict[str, Handler] = {}


def register_kind(kind: str, handler: Handler) -> None:
    """Route `payment_request.*` events whose `data.metadata.kind` is `kind` to `handler`."""
    _kinds[kind] = handler


def register_type(prefix: str, handler: Handler) -> None:
    """Route events whose type starts with `prefix` (e.g. `refund.`) to `handler`."""
    _types[prefix] = handler


def handler_for(event: ProviderEvent) -> Handler | None:
    if event.type.startswith(PAYMENT_REQUEST_PREFIX):
        return _kinds.get(str(_metadata(event).get("kind", "")))
    matches = [prefix for prefix in _types if event.type.startswith(prefix)]
    return _types[max(matches, key=len)] if matches else None


def _metadata(event: ProviderEvent) -> dict[str, Any]:
    md = event.data.get("metadata")
    return md if isinstance(md, dict) else {}


def uuid_or_none(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def process(event: ProviderEvent, body: bytes) -> tuple[str, str | None]:
    """Store and apply one verified event. Returns `("duplicate", None)` or `("processed", result)`.

    Runs in one transaction; exceptions propagate after the rollback (the caller answers 500).
    """
    md = _metadata(event)
    with transaction.atomic():
        try:
            with transaction.atomic():
                record = PaymentEvent.objects.create(
                    provider=providers.modes().get("payments", "fake"),
                    provider_event_id=event.id,
                    type=event.type,
                    kind=str(md.get("kind", ""))[:30],
                    contract_id=uuid_or_none(md.get("contract_id")),
                    phase_id=uuid_or_none(md.get("phase_id")),
                    payment_request_id=str(event.data.get("payment_request_id") or "")[:100],
                    amount_minor=_int_or_none(event.data.get("amount_minor")),
                    fee_minor=_int_or_none(event.data.get("fee_minor")),
                    currency=str(event.data.get("currency") or "")[:3],
                    payload_hash=hashlib.sha256(body).hexdigest(),
                    received_at=timezone.now(),
                )
        except IntegrityError:
            logger.info("payments.webhook", extra={"provider_event_id": event.id, "type": event.type, "result": "dup"})
            return "duplicate", None
        handler = handler_for(event)
        if handler is None:
            logger.warning("payments.webhook.ignored", extra={"provider_event_id": event.id, "type": event.type})
            outcome = HandlerResult("ignored", False)
        else:
            outcome = handler(event, record)
        record.result = outcome.result
        record.applied = outcome.applied
        record.unmatched_reason = outcome.unmatched_reason
        record.processed_at = timezone.now()
        record.contract_id = outcome.contract_id or record.contract_id
        record.phase_id = outcome.phase_id or record.phase_id
        record.journal_entry = outcome.entry
        record.save(
            update_fields=[
                "result",
                "applied",
                "unmatched_reason",
                "processed_at",
                "contract_id",
                "phase_id",
                "journal_entry",
                "updated_at",
            ]
        )
    logger.info("payments.webhook", extra={"provider_event_id": event.id, "type": event.type, "result": outcome.result})
    return "processed", outcome.result
