"""`FakePaymentProvider` (FUND-F02): behaves like Stripe Connect + one Treasury financial account per contract.

Deterministic ids (`fa_1`, `pr_1`, `chg_1`, ...), state in `FakeState`, idempotency by key, failure injection
(`fake_payments.fail_next`). It never sees real card or bank numbers; `bank_last4` is always "6789".
Simulated payer behaviour (success, failure, ACH return, payout paid) lives in `crowdraise.payments.testing`.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import asdict, fields
from datetime import datetime, timedelta
from typing import Any, TypeVar

from django.conf import settings
from django.utils import timezone

from crowdraise.payments import signing
from crowdraise.payments.interface import PaymentProvider
from crowdraise.payments.state import FakeState
from crowdraise.payments.types import (
    CONNECTED_ACCOUNT_KINDS,
    METHODS,
    ConnectedAccount,
    HeldPaymentRef,
    MoveResult,
    PaymentRequest,
    PayoutResult,
    ProviderEvent,
    RefundResult,
    TransferResult,
)
from crowdraise.platform import money
from crowdraise.platform.errors import DomainError
from crowdraise.platform.providers import ProviderError

T = TypeVar("T")
BANK_LAST4 = "6789"
_RESULT_TYPES: dict[str, type] = {
    cls.__name__: cls
    for cls in (
        HeldPaymentRef,
        PaymentRequest,
        MoveResult,
        TransferResult,
        PayoutResult,
        RefundResult,
        ConnectedAccount,
    )
}


def _encode(result: object) -> dict[str, Any]:
    data = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in asdict(result).items()}  # type: ignore[call-overload]
    return {"type": type(result).__name__, "data": data}


def _decode(doc: dict[str, Any]) -> Any:
    cls = _RESULT_TYPES[doc["type"]]
    data = dict(doc["data"])
    for f in fields(cls):
        if f.name == "expires_at" and isinstance(data.get(f.name), str):
            data[f.name] = datetime.fromisoformat(data[f.name])
    return cls(**data)


def check_amount(amount_minor: int) -> None:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor <= 0:
        raise ValueError("amount_minor must be a positive int in minor units")


def check_currency(currency: str) -> None:
    if currency != "USD":
        raise DomainError("currency_not_supported", "Only USD is supported for now.", 422, {"currency": currency})


def not_found(kind: str, ref: str) -> DomainError:
    return DomainError("not_found", f"No such {kind}.", 404, {"id": ref})


def processing_cost(amount_minor: int, method: str) -> int:
    """ACH: min(round_half_up(amount × FAKE_ACH_FEE_PCT %), FAKE_ACH_FEE_CAP_MINOR); card: 2.9% + 30."""
    if method == "ach_debit":
        return min(money.percent_of(amount_minor, settings.FAKE_ACH_FEE_PCT), int(settings.FAKE_ACH_FEE_CAP_MINOR))
    if method == "card":
        return money.percent_of(amount_minor, settings.FAKE_CARD_FEE_PCT) + int(settings.FAKE_CARD_FEE_FIXED_MINOR)
    raise ValueError(f"unknown payment method {method!r}")


def request_cost(doc: dict[str, Any]) -> int:
    """What the processor keeps of a payment: the cost CrowdRaise added to it (`metadata.cost_minor`), so the fake's
    money always matches the ledger; the price table when the request does not say."""
    stated = str((doc.get("metadata") or {}).get("cost_minor") or "")
    return int(stated) if stated.isdigit() else processing_cost(doc["amount_minor"], doc["method"])


def change_platform(state: FakeState, currency: str, delta: int) -> int:
    """Move the platform balance of `currency` by `delta` (0 reads it)."""
    return state.add(f"platform:{currency}", delta)


def payment_request_from(doc: dict[str, Any]) -> PaymentRequest:
    expires_at = datetime.fromisoformat(doc["expires_at"])
    status = doc["status"]
    if status == "requires_payment_method" and timezone.now() > expires_at:
        status = "expired"
    return PaymentRequest(
        id=doc["id"],
        url=doc["url"],
        status=status,
        amount_minor=doc["amount_minor"],
        currency=doc["currency"],
        method=doc["method"],
        expires_at=expires_at,
        metadata=dict(doc["metadata"]),
        charge_id=doc.get("charge_id"),
        failure_code=doc.get("failure_code"),
        return_code=doc.get("return_code"),
        success_url=doc.get("success_url", ""),
        cancel_url=doc.get("cancel_url", ""),
    )


class FakePaymentProvider(PaymentProvider):
    def __init__(self) -> None:
        self.state = FakeState()

    # --- assertions -------------------------------------------------------------------------------------------
    @property
    def calls(self) -> list[tuple[str, dict[str, Any]]]:
        """Every call made, in order, as `(method, kwargs)`."""
        return [(item["method"], item["kwargs"]) for item in self.state.items("calls")]

    @property
    def replays(self) -> list[tuple[str, str]]:
        """Calls answered from the idempotency store: `(method, idempotency_key)`; they changed nothing."""
        return [(item["method"], item["key"]) for item in self.state.items("replays")]

    # --- plumbing ---------------------------------------------------------------------------------------------
    def _call(self, method: str, kwargs: dict[str, Any]) -> None:
        self.state.append("calls", {"method": method, "kwargs": json.loads(json.dumps(kwargs, default=str))})
        pending = self.state.get("fail", method)
        if pending and pending["times"] > 0:
            pending["times"] -= 1
            if pending["times"]:
                self.state.put("fail", method, pending)
            else:
                self.state.delete("fail", method)
            raise ProviderError(pending["error"])

    def _once(self, method: str, kwargs: dict[str, Any], create: Callable[[], T]) -> T:
        key = kwargs["idempotency_key"]
        args = json.dumps({k: v for k, v in kwargs.items() if k != "idempotency_key"}, sort_keys=True, default=str)
        self._call(method, kwargs)
        stored = self.state.get("idem", key)
        if stored is not None:
            if stored["method"] != method or stored["args"] != args:
                raise DomainError(
                    "idempotency_conflict",
                    "This idempotency key was already used with different arguments.",
                    409,
                    {"idempotency_key": key},
                )
            self.state.append("replays", {"method": method, "key": key})
            return _decode(stored["result"])  # type: ignore[no-any-return]
        result = create()
        self.state.put("idem", key, {"method": method, "args": args, "result": _encode(result)})
        return result

    def _account(self, financial_account_id: str) -> dict[str, Any]:
        doc = self.state.get("financial_accounts", financial_account_id)
        if doc is None:
            raise not_found("financial account", financial_account_id)
        return doc

    def _payment_request_doc(self, payment_request_id: str) -> dict[str, Any]:
        doc = self.state.get("payment_requests", payment_request_id)
        if doc is None:
            raise not_found("payment request", payment_request_id)
        return doc

    # --- interface --------------------------------------------------------------------------------------------
    def create_held_payment(self, *, contract_id: str, currency: str, idempotency_key: str) -> HeldPaymentRef:
        check_currency(currency)

        def create() -> HeldPaymentRef:
            fa_id = self.state.next_id("fa")
            self.state.put(
                "financial_accounts",
                fa_id,
                {"id": fa_id, "contract_id": contract_id, "currency": currency, "balance_minor": 0},
            )
            return HeldPaymentRef(financial_account_id=fa_id, transfer_group=f"contract_{contract_id}")

        kwargs = {"contract_id": contract_id, "currency": currency, "idempotency_key": idempotency_key}
        return self._once("create_held_payment", kwargs, create)

    def estimate_processing_cost(self, *, amount_minor: int, currency: str, method: str) -> int:
        check_amount(amount_minor)
        check_currency(currency)
        self._call("estimate_processing_cost", {"amount_minor": amount_minor, "currency": currency, "method": method})
        return processing_cost(amount_minor, method)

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
        check_amount(amount_minor)
        check_currency(currency)
        if method not in METHODS:
            raise ValueError(f"unknown payment method {method!r}")
        if any(not isinstance(k, str) or not isinstance(v, str) for k, v in metadata.items()):
            raise ValueError("metadata values must be strings")
        if metadata.get("kind") == "funding" and method != "ach_debit":
            raise DomainError("method_not_allowed", "Investments can only be paid by ACH bank debit.", 422)

        def create() -> PaymentRequest:
            pr_id = self.state.next_id("pr")
            expires_at = timezone.now() + timedelta(hours=settings.PAYMENT_REQUEST_TTL_HOURS)
            doc = {
                "id": pr_id,
                "url": f"{settings.API_BASE_URL}/dev/fake-pay/{pr_id}",
                "status": "requires_payment_method",
                "amount_minor": amount_minor,
                "currency": currency,
                "method": method,
                "expires_at": expires_at.isoformat(),
                "metadata": dict(metadata),
                "success_url": success_url,
                "cancel_url": cancel_url,
                "charge_id": None,
                "refunded_minor": 0,
                "failure_code": None,
                "return_code": None,
            }
            self.state.put("payment_requests", pr_id, doc)
            return payment_request_from(doc)

        kwargs = {
            "amount_minor": amount_minor,
            "currency": currency,
            "method": method,
            "metadata": dict(metadata),
            "success_url": success_url,
            "cancel_url": cancel_url,
            "idempotency_key": idempotency_key,
        }
        return self._once("create_payment_request", kwargs, create)

    def get_payment_request(self, payment_request_id: str) -> PaymentRequest:
        self._call("get_payment_request", {"payment_request_id": payment_request_id})
        return payment_request_from(self._payment_request_doc(payment_request_id))

    def _move(self, method: str, kwargs: dict[str, Any], sign_: int) -> MoveResult:
        check_amount(kwargs["amount_minor"])
        check_currency(kwargs["currency"])

        def create() -> MoveResult:
            account = self._account(kwargs["financial_account_id"])
            mv_id = self.state.next_id("mv")
            if sign_ < 0 and account["balance_minor"] < kwargs["amount_minor"]:
                return MoveResult(id=mv_id, status="failed", failure_code="insufficient_funds")
            account["balance_minor"] += sign_ * kwargs["amount_minor"]
            self.state.put("financial_accounts", account["id"], account)
            self.state.put("moves", mv_id, {"id": mv_id, "method": method, **kwargs})
            change_platform(self.state, kwargs["currency"], -sign_ * kwargs["amount_minor"])
            return MoveResult(id=mv_id, status="succeeded")

        return self._once(method, kwargs, create)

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
        kwargs = {
            "financial_account_id": financial_account_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "transfer_group": transfer_group,
            "source_ref": source_ref,
            "idempotency_key": idempotency_key,
        }
        return self._move("move_to_financial_account", kwargs, +1)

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
        kwargs = {
            "financial_account_id": financial_account_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "transfer_group": transfer_group,
            "destination": destination,
            "idempotency_key": idempotency_key,
        }
        return self._move("move_from_financial_account", kwargs, -1)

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
        check_amount(amount_minor)
        check_currency(currency)

        def create() -> TransferResult:
            account = self._account(from_financial_account_id)
            connected = self.state.get("connected_accounts", connected_account_id)
            if connected is None:
                raise not_found("connected account", connected_account_id)
            tr_id = self.state.next_id("tr")
            if account["balance_minor"] < amount_minor:
                return TransferResult(
                    id=tr_id, status="failed", destination=connected_account_id, failure_code="insufficient_funds"
                )
            account["balance_minor"] -= amount_minor
            connected["balance_minor"] += amount_minor
            self.state.put("financial_accounts", account["id"], account)
            self.state.put("connected_accounts", connected_account_id, connected)
            self.state.put(
                "transfers",
                tr_id,
                {
                    "id": tr_id,
                    "transfer_group": transfer_group,
                    "amount": amount_minor,
                    "destination": connected_account_id,
                    "reversed_minor": 0,
                },
            )
            return TransferResult(id=tr_id, status="succeeded", destination=connected_account_id)

        kwargs = {
            "from_financial_account_id": from_financial_account_id,
            "connected_account_id": connected_account_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "transfer_group": transfer_group,
            "idempotency_key": idempotency_key,
        }
        return self._once("transfer_to_connected_account", kwargs, create)

    def reverse_transfer(
        self, *, transfer_id: str, amount_minor: int, to_financial_account_id: str, idempotency_key: str
    ) -> TransferResult:
        check_amount(amount_minor)

        def create() -> TransferResult:
            transfer = self.state.get("transfers", transfer_id)
            if transfer is None:
                raise not_found("transfer", transfer_id)
            account = self._account(to_financial_account_id)
            destination = str(transfer.get("destination") or "")
            connected = self.state.get("connected_accounts", destination)
            if connected is None:
                raise not_found("connected account", destination)
            trr_id = self.state.next_id("trr")
            left = int(transfer["amount"]) - int(transfer.get("reversed_minor") or 0)
            if amount_minor > left:
                return TransferResult(
                    id=trr_id, status="failed", destination=destination, failure_code="exceeds_transfer"
                )
            if connected["balance_minor"] < amount_minor:
                return TransferResult(
                    id=trr_id, status="failed", destination=destination, failure_code="insufficient_funds"
                )
            connected["balance_minor"] -= amount_minor
            account["balance_minor"] += amount_minor
            transfer["reversed_minor"] = int(transfer.get("reversed_minor") or 0) + amount_minor
            self.state.put("connected_accounts", destination, connected)
            self.state.put("financial_accounts", account["id"], account)
            self.state.put("transfers", transfer_id, transfer)
            return TransferResult(id=trr_id, status="succeeded", destination=destination)

        kwargs = {
            "transfer_id": transfer_id,
            "amount_minor": amount_minor,
            "to_financial_account_id": to_financial_account_id,
            "idempotency_key": idempotency_key,
        }
        return self._once("reverse_transfer", kwargs, create)

    def create_payout(
        self, *, connected_account_id: str, amount_minor: int, currency: str, idempotency_key: str
    ) -> PayoutResult:
        check_amount(amount_minor)
        check_currency(currency)

        def create() -> PayoutResult:
            connected = self.state.get("connected_accounts", connected_account_id)
            if connected is None:
                raise not_found("connected account", connected_account_id)
            po_id = self.state.next_id("po")
            if connected["balance_minor"] < amount_minor:
                return PayoutResult(id=po_id, status="failed", failure_code="insufficient_funds")
            connected["balance_minor"] -= amount_minor
            self.state.put("connected_accounts", connected_account_id, connected)
            self.state.put(
                "payouts",
                po_id,
                {
                    "id": po_id,
                    "status": "pending",
                    "connected_account_id": connected_account_id,
                    "amount_minor": amount_minor,
                    "currency": currency,
                },
            )
            return PayoutResult(id=po_id, status="pending")

        kwargs = {
            "connected_account_id": connected_account_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "idempotency_key": idempotency_key,
        }
        return self._once("create_payout", kwargs, create)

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
        check_amount(amount_minor)
        check_currency(currency)

        def create() -> RefundResult:
            pr = self._payment_request_doc(payment_request_id)
            if pr["status"] != "succeeded" or not pr["charge_id"]:
                raise DomainError(
                    "payment_not_refundable", "Only a succeeded payment can be refunded.", 422, {"status": pr["status"]}
                )
            unrefunded = pr["amount_minor"] - pr["refunded_minor"]
            if amount_minor > unrefunded:
                raise DomainError(
                    "refund_exceeds_charge",
                    "The refund is larger than what is left of the payment.",
                    422,
                    {"unrefunded_minor": unrefunded},
                )
            re_id = self.state.next_id("re")
            if source_financial_account_id is not None:
                account = self._account(source_financial_account_id)
                if account["balance_minor"] < amount_minor:
                    return RefundResult(
                        id=re_id, status="failed", amount_minor=amount_minor, failure_code="insufficient_funds"
                    )
                account["balance_minor"] -= amount_minor
                self.state.put("financial_accounts", account["id"], account)
            else:
                change_platform(self.state, currency, -amount_minor)
            pr["refunded_minor"] += amount_minor
            self.state.put("payment_requests", payment_request_id, pr)
            self.state.put(
                "refunds", re_id, {"id": re_id, "payment_request_id": payment_request_id, "amount": amount_minor}
            )
            return RefundResult(id=re_id, status="succeeded", amount_minor=amount_minor)

        kwargs = {
            "payment_request_id": payment_request_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "source_financial_account_id": source_financial_account_id,
            "transfer_group": transfer_group,
            "reason": reason,
            "idempotency_key": idempotency_key,
        }
        return self._once("refund", kwargs, create)

    def financial_account_balance(self, financial_account_id: str) -> int:
        self._call("financial_account_balance", {"financial_account_id": financial_account_id})
        return int(self._account(financial_account_id)["balance_minor"])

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
        check_amount(amount_minor)
        check_currency(currency)

        def create() -> TransferResult:
            connected = self.state.get("connected_accounts", connected_account_id)
            if connected is None:
                raise not_found("connected account", connected_account_id)
            tr_id = self.state.next_id("tr")
            if change_platform(self.state, currency, -amount_minor) < 0:
                change_platform(self.state, currency, amount_minor)
                return TransferResult(
                    id=tr_id, status="failed", destination=connected_account_id, failure_code="insufficient_funds"
                )
            connected["balance_minor"] += amount_minor
            self.state.put("connected_accounts", connected_account_id, connected)
            self.state.put(
                "transfers",
                tr_id,
                {
                    "id": tr_id,
                    "transfer_group": transfer_group,
                    "amount": amount_minor,
                    "destination": connected_account_id,
                    "source_charge_id": source_charge_id,
                    "reversed_minor": 0,
                },
            )
            return TransferResult(id=tr_id, status="succeeded", destination=connected_account_id)

        kwargs = {
            "connected_account_id": connected_account_id,
            "amount_minor": amount_minor,
            "currency": currency,
            "transfer_group": transfer_group,
            "source_charge_id": source_charge_id,
            "idempotency_key": idempotency_key,
        }
        return self._once("transfer_from_platform", kwargs, create)

    def platform_balance(self, currency: str) -> int:
        check_currency(currency)
        self._call("platform_balance", {"currency": currency})
        return change_platform(self.state, currency, 0)

    def create_connected_account(self, *, owner_ref: str, kind: str, idempotency_key: str) -> ConnectedAccount:
        if kind not in CONNECTED_ACCOUNT_KINDS:
            raise ValueError(f"unknown connected account kind {kind!r}")

        def create() -> ConnectedAccount:
            acct_id = self.state.next_id("acct")
            doc = {
                "id": acct_id,
                "kind": kind,
                "owner_ref": owner_ref,
                "balance_minor": 0,
                # MILE-A10: stored so `simulate_account_updated` can change them; ready at creation by default.
                "payouts_enabled": True,
                "details_submitted": True,
                "bank_last4": BANK_LAST4,
                "external_account_id": f"ba_{acct_id}",
            }
            self.state.put("connected_accounts", acct_id, doc)
            return self._connected(doc)

        kwargs = {"owner_ref": owner_ref, "kind": kind, "idempotency_key": idempotency_key}
        return self._once("create_connected_account", kwargs, create)

    @staticmethod
    def _connected(doc: dict[str, Any]) -> ConnectedAccount:
        # The fake has no hosted onboarding: accounts are ready for payouts as soon as they exist, until a test
        # changes them with `fake_payments.simulate_account_updated` (MILE-A10).
        return ConnectedAccount(
            id=doc["id"],
            kind=doc["kind"],
            payouts_enabled=bool(doc.get("payouts_enabled", True)),
            details_submitted=bool(doc.get("details_submitted", True)),
            bank_last4=doc.get("bank_last4", BANK_LAST4),
            external_account_id=doc.get("external_account_id", f"ba_{doc['id']}"),
        )

    @staticmethod
    def connected_snapshot(doc: dict[str, Any]) -> dict[str, Any]:
        """The `account.updated` webhook `data` for a stored connected account (MILE-A10)."""
        account = FakePaymentProvider._connected(doc)
        return {
            "connected_account_id": account.id,
            "kind": account.kind,
            "payouts_enabled": account.payouts_enabled,
            "details_submitted": account.details_submitted,
            "bank_last4": account.bank_last4,
            "external_account_id": account.external_account_id,
        }

    def create_account_link(self, *, connected_account_id: str, return_url: str, refresh_url: str) -> str:
        self._call(
            "create_account_link",
            {"connected_account_id": connected_account_id, "return_url": return_url, "refresh_url": refresh_url},
        )
        if self.state.get("connected_accounts", connected_account_id) is None:
            raise not_found("connected account", connected_account_id)
        return return_url

    def get_connected_account(self, connected_account_id: str) -> ConnectedAccount:
        self._call("get_connected_account", {"connected_account_id": connected_account_id})
        doc = self.state.get("connected_accounts", connected_account_id)
        if doc is None:
            raise not_found("connected account", connected_account_id)
        return self._connected(doc)

    def verify_webhook(self, *, payload: bytes, headers: Mapping[str, str]) -> ProviderEvent:
        return signing.verify(payload=payload, headers=headers)
