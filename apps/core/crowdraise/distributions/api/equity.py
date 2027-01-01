"""`POST /ledger/equity/{mode}`: the public face of `distributions.calculator`. Reads and writes nothing."""

from collections.abc import Callable
from dataclasses import asdict
from decimal import Decimal, InvalidOperation
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import serializers
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.auth.permissions import IsActiveUser
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import calculator
from crowdraise.distributions import constants as c
from crowdraise.distributions.api.serializers import StrictIntegerField
from crowdraise.platform.errors import DomainError
from crowdraise.platform.throttling import GlobalUserThrottle

MAX_HOLDERS = 200
MAX_SHARES = Decimal(c.MAX_AMOUNT_MINOR)
MIN_PRICE = Decimal("1e-10")


class DecimalStringField(serializers.Field[Decimal, str, str, Decimal]):
    """A decimal number sent as a JSON string; numbers are refused so nothing passes through a float."""

    default_error_messages = {
        "invalid": "Send a decimal number as a string.",
        "range": "Must be between {low} and {high}.",
    }

    def __init__(self, *, low: Decimal, high: Decimal, **kwargs: Any) -> None:
        self.low, self.high = low, high
        super().__init__(**kwargs)

    def to_internal_value(self, data: Any) -> Decimal:
        if not isinstance(data, str) or len(data) > 40:
            self.fail("invalid")
        try:
            value = Decimal(data)
        except InvalidOperation:
            self.fail("invalid")
        if not value.is_finite():
            self.fail("invalid")
        if not self.low <= value <= self.high:
            self.fail("range", low=self.low, high=self.high)
        return value

    def to_representation(self, value: Decimal) -> str:
        return format(value, "f")


def _money(low: int = 0, **kwargs: Any) -> StrictIntegerField:
    return StrictIntegerField(min_value=low, max_value=c.MAX_AMOUNT_MINOR, **kwargs)


def _pct(**kwargs: Any) -> DecimalStringField:
    return DecimalStringField(low=Decimal(0), high=Decimal(100), **kwargs)


def _shares(**kwargs: Any) -> DecimalStringField:
    return DecimalStringField(low=MIN_PRICE, high=MAX_SHARES, **kwargs)


def _unique(rows: list[dict[str, Any]], key: str) -> None:
    if len({r[key] for r in rows}) != len(rows):
        raise serializers.ValidationError(f"Each {key} may appear once.")


class PricedRoundInput(serializers.Serializer[Any]):
    pre_money_valuation = _money(1)
    investment_amount = _money(1)
    shares_outstanding = _shares(required=False)

    def compute(self) -> Any:
        v = self.validated_data
        return calculator.priced_round(v["pre_money_valuation"], v["investment_amount"], v.get("shares_outstanding"))


class SafeInput(serializers.Serializer[Any]):
    investment_amount = _money(1)
    next_round_pre_money = _money(1)
    next_round_price = DecimalStringField(low=MIN_PRICE, high=MAX_SHARES)
    valuation_cap = _money(1, required=False)
    discount_pct = DecimalStringField(low=Decimal(0), high=Decimal("99.999999"), required=False)
    pre_money_shares = _shares(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "valuation_cap" in attrs and "pre_money_shares" not in attrs:
            raise serializers.ValidationError({"pre_money_shares": ["Required with a valuation cap."]})
        return attrs

    def compute(self) -> Any:
        v = self.validated_data
        try:
            return calculator.safe_conversion(
                investment_minor=v["investment_amount"],
                next_round_pre_money_minor=v["next_round_pre_money"],
                next_round_price=v["next_round_price"],
                valuation_cap_minor=v.get("valuation_cap"),
                discount_pct=v.get("discount_pct"),
                pre_money_shares=v.get("pre_money_shares"),
            )
        except calculator.PriceMismatch:
            raise serializers.ValidationError(
                {"next_round_price": ["Does not match the pre-money valuation divided by the shares."]}
            ) from None


class _Holder(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100)
    shares = DecimalStringField(low=Decimal(0), high=MAX_SHARES)


class _Issuance(serializers.Serializer[Any]):
    name = serializers.CharField(max_length=100)
    shares = _shares()


class CapTableInput(serializers.Serializer[Any]):
    holders = serializers.ListField(child=_Holder(), min_length=1, max_length=MAX_HOLDERS)
    new_issuance = _Issuance(required=False)

    def validate_holders(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        _unique(rows, "name")
        if not any(r["shares"] for r in rows):
            raise serializers.ValidationError("A cap table needs some shares.")
        return rows

    def compute(self) -> Any:
        v = self.validated_data
        issuance = v.get("new_issuance")
        return calculator.cap_table(
            [(h["name"], h["shares"]) for h in v["holders"]],
            (issuance["name"], issuance["shares"]) if issuance else None,
        )


class _Share(serializers.Serializer[Any]):
    id = serializers.CharField(max_length=100)
    pct = _pct()


class DistributionInput(serializers.Serializer[Any]):
    net_profit = _money(-c.MAX_AMOUNT_MINOR)
    carry_forward = _money()
    ratio_pct = _pct()
    holders = serializers.ListField(child=_Share(), min_length=1, max_length=MAX_HOLDERS)

    def validate_holders(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        _unique(rows, "id")
        if sum(r["pct"] for r in rows) > 100:
            raise serializers.ValidationError("Percentages add up to more than 100.")
        return rows

    def compute(self) -> Any:
        v = self.validated_data
        return calculator.distribution(
            v["net_profit"], v["carry_forward"], v["ratio_pct"], [(h["id"], h["pct"]) for h in v["holders"]]
        )


MODES: dict[str, Callable[..., Any]] = {
    "priced_round": PricedRoundInput,
    "safe_conversion": SafeInput,
    "cap_table": CapTableInput,
    "distribution": DistributionInput,
}

_EXAMPLES = {
    "priced_round": {"pre_money_valuation": 800000000, "investment_amount": 200000000},
    "safe_conversion": {
        "investment_amount": 10000000,
        "next_round_pre_money": 1000000000,
        "next_round_price": "1000",
        "valuation_cap": 500000000,
        "discount_pct": "20",
        "pre_money_shares": "1000000",
    },
    "cap_table": {"holders": [{"name": "Founder", "shares": "900"}], "new_issuance": {"name": "Seed", "shares": "100"}},
    "distribution": {
        "net_profit": 1000000,
        "carry_forward": 400000,
        "ratio_pct": "50",
        "holders": [{"id": "a", "pct": "10"}],
    },
}


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(v) for v in value]
    return value


class EquityCalculatorView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = [GlobalUserThrottle]

    @extend_schema(
        operation_id="ledger_equity_calculate",
        tags=["distributions"],
        request=OpenApiTypes.OBJECT,
        examples=[OpenApiExample(mode, value=body, request_only=True) for mode, body in _EXAMPLES.items()],
        responses={
            200: OpenApiTypes.OBJECT,
            400: error_response(
                "Invalid input.",
                error_example(
                    "validation_error",
                    "Some fields are invalid.",
                    {"fields": {"ratio_pct": ["Send a decimal number as a string."]}},
                    "400",
                ),
            ),
            404: error_response("Unknown mode.", error_example("not_found", "Not found.", {}, "404")),
        },
    )
    def post(self, request: Request, mode: str) -> Response:
        if mode not in MODES:
            raise DomainError("not_found", "Not found.", 404)
        inputs = MODES[mode](data=request.data)
        inputs.is_valid(raise_exception=True)
        return Response(_jsonable(asdict(inputs.compute())))
