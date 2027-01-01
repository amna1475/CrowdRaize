"""Drive the fake payment provider from tests and dev (FUND-F02).

    from crowdraise.payments.testing import fake_payments

Each `simulate_*` changes the fake's state and sends one signed webhook (FUND-A9 envelope, `CR-Signature`) to
`/api/v1/webhooks/payments`: through Django's test `Client` when `FAKE_PAYMENTS_DELIVERY=client` (default under
pytest, synchronous, so `drain()` sees the result) or as the Celery task `payments.deliver_fake_webhook` (dev).
`FAKE_PAYMENTS_DELIVER=false` only signs and records the body, so a test can post it itself (duplicates, replays).
"""

import json
import time
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db import transaction

from crowdraise.payments import signing
from crowdraise.payments.fake import (
    FakePaymentProvider,
    change_platform_balance,
    not_found,
    payment_request_from,
    processing_cost,
)
from crowdraise.payments.state import FakeState
from crowdraise.platform.errors import DomainError

WEBHOOK_PATH = "/api/v1/webhooks/payments"


@dataclass(frozen=True)
class SentWebhook:
    body: bytes
    headers: dict[str, str]
    delivered_status: int | None  # HTTP status for client delivery, None when queued or switched off


def _state() -> FakeState:
    return FakeState()


def signed_webhook(event: dict[str, Any], *, timestamp: int | None = None) -> tuple[bytes, dict[str, str]]:
    """Body and headers for `event`, signed like the provider would. `timestamp` lets a test make a stale header."""
    body = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    return body, signing.sign(body, timestamp=timestamp)


def _deliver(body: bytes, headers: dict[str, str]) -> int | None:
    if not settings.FAKE_PAYMENTS_DELIVER:
        return None
    if settings.FAKE_PAYMENTS_DELIVERY == "client":
        from django.test import Client

        response = Client().post(WEBHOOK_PATH, data=body, content_type="application/json", headers=headers)
        return int(response.status_code)
    from crowdraise.payments.tasks import deliver_fake_webhook

    transaction.on_commit(lambda: deliver_fake_webhook.delay(body.decode(), headers))
    return None


def _send(event_type: str, data: dict[str, Any]) -> SentWebhook:
    state = _state()
    event = {"id": state.next_id("evt"), "type": event_type, "created": int(time.time()), "data": data}
    body, headers = signed_webhook(event)
    state.append("webhooks", {"id": event["id"], "type": event_type})
    return SentWebhook(body=body, headers=headers, delivered_status=_deliver(body, headers))


def _payment_request(payment_request_id: str) -> dict[str, Any]:
    doc = _state().get("payment_requests", payment_request_id)
    if doc is None:
        raise not_found("payment request", payment_request_id)
    return doc


def _bad_state(doc: dict[str, Any], to: str) -> DomainError:
    return DomainError(
        "invalid_payment_state",
        f"A {doc['status']} payment request cannot become {to}.",
        409,
        {"status": doc["status"], "to": to},
    )


def _payment_event(doc: dict[str, Any], event_type: str) -> SentWebhook:
    fee = processing_cost(doc["amount_minor"], doc["method"]) if doc["charge_id"] else 0
    return _send(
        event_type,
        {
            "payment_request_id": doc["id"],
            "charge_id": doc["charge_id"],
            "amount_minor": doc["amount_minor"],
            "currency": doc["currency"],
            "method": doc["method"],
            "metadata": doc["metadata"],
            "failure_code": doc["failure_code"],
            "return_code": doc["return_code"],
            "fee_minor": fee,
        },
    )


def _transition(payment_request_id: str, to: str, allowed_from: tuple[str, ...], **changes: Any) -> SentWebhook:
    state = _state()
    doc = _payment_request(payment_request_id)
    current = payment_request_from(doc).status  # sees `expired`
    if current not in allowed_from:
        doc["status"] = current
        raise _bad_state(doc, to)
    doc.update(status=to, **changes)
    state.put("payment_requests", payment_request_id, doc)
    if to in ("succeeded", "returned"):  # money reaching, or leaving again, the platform balance
        net = doc["amount_minor"] - processing_cost(doc["amount_minor"], doc["method"])
        change_platform_balance(state, doc["currency"], net if to == "succeeded" else -net)
    return _payment_event(doc, f"payment_request.{to}")


class _FakePayments:
    """Namespace object so callers write `fake_payments.simulate_success(pr_id)`."""

    def simulate_processing(self, payment_request_id: str) -> SentWebhook:
        return _transition(payment_request_id, "processing", ("requires_payment_method",))

    def simulate_success(self, payment_request_id: str) -> SentWebhook:
        charge_id = _state().next_id("chg")
        return _transition(
            payment_request_id, "succeeded", ("requires_payment_method", "processing"), charge_id=charge_id
        )

    def simulate_failure(self, payment_request_id: str, failure_code: str = "insufficient_funds") -> SentWebhook:
        return _transition(
            payment_request_id, "failed", ("requires_payment_method", "processing"), failure_code=failure_code
        )

    def simulate_ach_return(self, payment_request_id: str, return_code: str = "R01") -> SentWebhook:
        return _transition(payment_request_id, "returned", ("succeeded",), return_code=return_code)

    def simulate_payout_paid(self, payout_id: str) -> SentWebhook:
        state = _state()
        payout = state.get("payouts", payout_id)
        if payout is None:
            raise not_found("payout", payout_id)
        if payout["status"] != "pending":
            raise DomainError(
                "invalid_payout_state",
                f"A {payout['status']} payout cannot be paid.",
                409,
                {"status": payout["status"]},
            )
        payout["status"] = "paid"
        state.put("payouts", payout_id, payout)
        return _send(
            "payout.paid",
            {
                "payout_id": payout_id,
                "connected_account_id": payout["connected_account_id"],
                "amount_minor": payout["amount_minor"],
                "currency": payout["currency"],
            },
        )

    def simulate_payout_failed(self, payout_id: str, failure_code: str = "account_closed") -> SentWebhook:
        """The bank refused a pending payout (MILE-A10): the money goes back to the connected account and a signed
        `payout.failed` is sent."""
        state = _state()
        payout = state.get("payouts", payout_id)
        if payout is None:
            raise not_found("payout", payout_id)
        if payout["status"] != "pending":
            raise DomainError(
                "invalid_payout_state",
                f"A {payout['status']} payout cannot fail.",
                409,
                {"status": payout["status"]},
            )
        payout["status"] = "failed"
        state.put("payouts", payout_id, payout)
        connected = state.get("connected_accounts", payout["connected_account_id"])
        if connected is not None:
            connected["balance_minor"] = connected.get("balance_minor", 0) + payout["amount_minor"]
            state.put("connected_accounts", payout["connected_account_id"], connected)
        return _send(
            "payout.failed",
            {
                "payout_id": payout_id,
                "connected_account_id": payout["connected_account_id"],
                "amount_minor": payout["amount_minor"],
                "currency": payout["currency"],
                "failure_code": failure_code,
            },
        )

    def simulate_account_updated(
        self,
        connected_account_id: str,
        *,
        payouts_enabled: bool | None = None,
        details_submitted: bool | None = None,
        bank_last4: str | None = None,
        external_account_id: str | None = None,
    ) -> SentWebhook:
        """Change a connected account (MILE-A10) and send `account.updated` with the full account in `data`."""
        state = _state()
        doc = state.get("connected_accounts", connected_account_id)
        if doc is None:
            raise not_found("connected account", connected_account_id)
        changes = {
            "payouts_enabled": payouts_enabled,
            "details_submitted": details_submitted,
            "bank_last4": bank_last4,
            "external_account_id": external_account_id,
        }
        doc.update({k: v for k, v in changes.items() if v is not None})
        state.put("connected_accounts", connected_account_id, doc)
        return _send("account.updated", FakePaymentProvider.connected_snapshot(doc))

    def signed_webhook(self, event: dict[str, Any], *, timestamp: int | None = None) -> tuple[bytes, dict[str, str]]:
        return signed_webhook(event, timestamp=timestamp)

    def fail_next(self, method: str, *, times: int = 1, error: str = "provider_error") -> None:
        """The next `times` calls of `method` raise `ProviderError(error)` (counts towards the circuit breaker)."""
        if times < 1:
            raise ValueError("times must be at least 1")
        _state().put("fail", method, {"times": times, "error": error})

    def fail_after(self, method: str, *, error: str = "provider_error") -> None:
        """The next `method` call with an idempotency key takes effect and then raises: a lost answer."""
        _state().put("fail_after", method, {"error": error})

    def inject_balance_error(self, target: str, delta_minor: int) -> None:
        """Make the provider's balance of `target` (a financial account id, or "platform") wrong by `delta_minor`."""
        state = _state()
        if target == "platform":
            change_platform_balance(state, "USD", delta_minor)
            return
        account = state.get("financial_accounts", target)
        if account is None:
            raise not_found("financial account", target)
        account["balance_minor"] += delta_minor
        state.put("financial_accounts", target, account)

    def payment_request(self, payment_request_id: str) -> dict[str, Any]:
        """Raw stored document (includes `refunded_minor`), for assertions."""
        return _payment_request(payment_request_id)

    def reset(self) -> None:
        """Forget every account, request, call and counter."""
        _state().reset()


fake_payments = _FakePayments()
