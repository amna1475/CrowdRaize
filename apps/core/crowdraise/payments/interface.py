"""`PaymentProvider`: the one door to the payment processor (FUND-F02). Nothing else in CrowdRaise imports Stripe.

The interface follows Stripe's own model so the real adapter is a mapping, not a redesign:
Connect separate charges and transfers (`transfer_group` ties them to one contract), a Treasury financial account
per contract (the held payment), and manual payouts whose timing CrowdRaise controls.

Rules for every implementation (the fake and the future Stripe adapter):
- Money is a positive `int` in minor units plus `currency`; zero, negative or non-int amounts raise `ValueError`.
  Only `"USD"` is supported for now: anything else raises `DomainError("currency_not_supported", 422)` (A-05).
- Every state-changing method takes `idempotency_key` as a required keyword. A repeated key with the same
  arguments returns the first result; with different arguments it raises `DomainError("idempotency_conflict", 409)`
  (Stripe: map its idempotency error to that).
- Transport or remote failures raise `ProviderError` (they count towards the circuit breaker); business answers
  (declined, insufficient funds) are results with `status="failed"` and a `failure_code`, or a `DomainError`.
- Never log payloads, secrets or signature headers; `GuardedProvider` logs one `provider.call` line per call.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping

from crowdraise.payments.errors import InvalidSignature, StaleEvent
from crowdraise.payments.types import (
    ConnectedAccount,
    HeldPaymentRef,
    MoveResult,
    PaymentRequest,
    PayoutResult,
    ProviderEvent,
    RefundResult,
    TransferResult,
)

__all__ = ["InvalidSignature", "PaymentProvider", "StaleEvent"]


class PaymentProvider(ABC):
    @abstractmethod
    def create_held_payment(self, *, contract_id: str, currency: str, idempotency_key: str) -> HeldPaymentRef:
        """Open the money container of one contract.

        Stripe: create a Treasury FinancialAccount on the platform account (metadata `contract_id`) and return its id;
        `transfer_group` is `f"contract_{contract_id}"` and is set on every charge, transfer and refund of the contract.
        """

    @abstractmethod
    def estimate_processing_cost(self, *, amount_minor: int, currency: str, method: str) -> int:
        """Processing cost CrowdRaise expects to pay for a payment of `amount_minor` by `method`, in minor units.

        ACH debit: `min(round_half_up(amount × pct / 100), cap)`; card: 2.9% + 30. Unknown methods raise `ValueError`.
        Stripe: the published price table (no API call); the actual fee arrives later as `fee_minor` on the webhook.
        """

    @abstractmethod
    def create_payment_request(
        self,
        *,
        amount_minor: int,
        currency: str,
        method: str,
        metadata: dict[str, str],
        success_url: str,
        cancel_url: str,
        idempotency_key: str,
    ) -> PaymentRequest:
        """Ask the payer for `amount_minor`. Status starts `requires_payment_method`; expires after the TTL.

        `method` is `"ach_debit"` (investments, module rule 14) or `"card"` (marketplace purchases only, D-37):
        `metadata["kind"] == "funding"` with any method but ACH raises
        `DomainError("method_not_allowed", "Investments can only be paid by ACH bank debit.", 422)`.
        `metadata` holds string values only (else `ValueError`) and comes back verbatim on every webhook.
        Stripe: a Checkout Session / PaymentIntent with `us_bank_account` (or `card`), `transfer_group` from metadata.
        """

    @abstractmethod
    def get_payment_request(self, payment_request_id: str) -> PaymentRequest:
        """Current state. `requires_payment_method` past `expires_at` reads as `expired`.

        Status rules: a `succeeded` request can later become `returned` (ACH return) but never `failed`;
        a `failed` or `expired` request never succeeds. Unknown id → `DomainError("not_found", 404)`.
        """

    @abstractmethod
    def move_to_financial_account(
        self,
        *,
        financial_account_id: str,
        amount_minor: int,
        currency: str,
        transfer_group: str,
        source_ref: str,
        idempotency_key: str,
    ) -> MoveResult:
        """Move settled funds of a charge (`source_ref`) from the platform balance into the contract's account.

        Stripe: an OutboundTransfer / InboundTransfer into the FinancialAccount. Credits the account balance.
        """

    @abstractmethod
    def move_from_financial_account(
        self,
        *,
        financial_account_id: str,
        amount_minor: int,
        currency: str,
        transfer_group: str,
        destination: str = "platform",
        idempotency_key: str,
    ) -> MoveResult:
        """Move funds out of the contract's account back to the platform balance (reverses a move after an ACH
        return). Insufficient balance → `MoveResult(status="failed", failure_code="insufficient_funds")`."""

    @abstractmethod
    def transfer_to_connected_account(
        self,
        *,
        from_financial_account_id: str,
        connected_account_id: str,
        amount_minor: int,
        currency: str,
        transfer_group: str,
        idempotency_key: str,
    ) -> TransferResult:
        """Pay a released amount from the contract's account to a connected account (founder's startup).

        Stripe: a Connect Transfer with `transfer_group`. Insufficient balance → `status="failed"`.
        """

    @abstractmethod
    def transfer_from_platform(
        self,
        *,
        connected_account_id: str,
        amount_minor: int,
        currency: str,
        transfer_group: str,
        source_charge_id: str | None = None,
        idempotency_key: str,
    ) -> TransferResult:
        """Pay a connected account from the platform balance (DIST-A17: distributions; MKT: seller earnings).

        Stripe: a Connect Transfer with `source_transaction`. Not enough balance → `status="failed"`,
        `insufficient_funds`.
        """

    @abstractmethod
    def platform_balance(self, currency: str) -> int:
        """Balance held on the platform account itself in minor units; negative after an ACH return is possible."""

    @abstractmethod
    def reverse_transfer(
        self, *, transfer_id: str, amount_minor: int, to_financial_account_id: str, idempotency_key: str
    ) -> TransferResult:
        """Take a transfer back from the connected account into the contract's account (MILE-F10, MILE-A12).

        Stripe: a Transfer Reversal, then an inbound move into the FinancialAccount. When the connected account no
        longer holds the money (paid out) → `status="failed", failure_code="insufficient_funds"`. Unknown transfer →
        `DomainError("not_found", 404)`.
        """

    @abstractmethod
    def create_payout(
        self, *, connected_account_id: str, amount_minor: int, currency: str, idempotency_key: str
    ) -> PayoutResult:
        """Manual payout from a connected account to its bank. Starts `pending`; `payout.paid` / `payout.failed`
        webhooks finish it. Stripe: Payout on the connected account (payout schedule set to manual)."""

    @abstractmethod
    def refund(
        self,
        *,
        payment_request_id: str,
        amount_minor: int,
        currency: str,
        source_financial_account_id: str | None,
        transfer_group: str,
        reason: str,
        idempotency_key: str,
    ) -> RefundResult:
        """Return money to the payer of a succeeded payment request.

        `source_financial_account_id=None` funds the refund from the platform balance; otherwise the contract's
        account is debited first (insufficient → `RefundResult(status="failed", failure_code="insufficient_funds")`).
        More than the unrefunded charge → `DomainError("refund_exceeds_charge", 422)`.
        """

    @abstractmethod
    def financial_account_balance(self, financial_account_id: str) -> int:
        """Available balance of a financial account in minor units (DIST-F07 reconciliation)."""

    @abstractmethod
    def transfer_from_platform(
        self,
        *,
        connected_account_id: str,
        amount_minor: int,
        currency: str,
        transfer_group: str,
        source_charge_id: str | None = None,
        idempotency_key: str,
    ) -> TransferResult:
        """Pay a connected account from the platform balance (DIST-F06: a distribution to an investor).

        Stripe: a Connect Transfer with `transfer_group` and, when given, `source_transaction=source_charge_id`, so it
        can use the charge before it is available. Not enough balance → `status="failed"`, `insufficient_funds`.
        """

    @abstractmethod
    def platform_balance(self, currency: str) -> int:
        """Money on the platform account itself in minor units, pending included (DIST-F07 reconciliation). It can be
        negative after an ACH return. Stripe: `Balance.available + Balance.pending` of `currency`."""

    @abstractmethod
    def create_connected_account(self, *, owner_ref: str, kind: str, idempotency_key: str) -> ConnectedAccount:
        """A Connect account for a startup, investor or seller (`kind`). Stripe: Express account, manual payouts."""

    @abstractmethod
    def create_account_link(self, *, connected_account_id: str, return_url: str, refresh_url: str) -> str:
        """URL of the provider-hosted onboarding for a connected account (Stripe: AccountLink)."""

    @abstractmethod
    def get_connected_account(self, connected_account_id: str) -> ConnectedAccount:
        """Current state of a connected account. Bank details are never returned beyond `bank_last4`."""

    @abstractmethod
    def verify_webhook(self, *, payload: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        """Check the signature on a webhook body and return the event.

        Raises `InvalidSignature` (missing/garbled header, wrong digest) or `StaleEvent` (timestamp more than
        300 s away). Stripe: `stripe.Webhook.construct_event` with the endpoint secret, mapped to these errors.
        """
