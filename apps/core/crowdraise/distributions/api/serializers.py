from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from rest_framework import serializers

from crowdraise.distributions import calculator
from crowdraise.distributions import constants as c

Data = dict[str, object]


# --- strict input fields ---------------------------------------------------------------------------------------------


class MinorField(serializers.IntegerField):
    """Whole cents. A JSON float, a boolean or text is refused: money never goes through a float."""

    def to_internal_value(self, data: Any) -> int:
        if isinstance(data, bool) or not isinstance(data, int):
            raise serializers.ValidationError("Send a whole number of cents.")
        return super().to_internal_value(data)


class DecimalText(serializers.DecimalField):
    """A decimal sent as a string (`"12.5"`); JSON numbers with a fraction would already have lost digits."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(max_digits=30, decimal_places=10, **kwargs)

    def to_internal_value(self, data: Any) -> Decimal:
        if not isinstance(data, str):
            raise serializers.ValidationError('Send this number as text, for example "12.5".')
        return super().to_internal_value(data)


def pct_field(**kwargs: Any) -> DecimalText:
    return DecimalText(min_value=Decimal(0), max_value=Decimal(100), **kwargs)


def shares_field(**kwargs: Any) -> DecimalText:
    return DecimalText(min_value=Decimal("0.0000000001"), **kwargs)


def _amount(**kwargs: Any) -> MinorField:
    return MinorField(**{"min_value": 0, "max_value": c.AMOUNT_MAX, **kwargs})


def places(value: Decimal | None, digits: int) -> str | None:
    """Rounded half up for output only."""
    if value is None:
        return None
    return format(value.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP), "f")


# --- P&L (F01) -------------------------------------------------------------------------------------------------------


class PnLCreateSerializer(serializers.Serializer[Data]):
    """Request body of `POST /startups/{id}/pnl`. All money in cents."""

    period_start = serializers.DateField()
    period_end = serializers.DateField(help_text="With `period_start`: one whole calendar month, quarter or year.")
    currency = serializers.CharField(min_length=3, max_length=3, default="USD")
    revenue_minor = _amount()
    expenses_minor = _amount()
    reported_net_minor = MinorField(
        required=False,
        allow_null=True,
        min_value=-c.AMOUNT_MAX,
        max_value=c.AMOUNT_MAX,
        help_text="The net result from your own books (optional). CrowdRaise computes it too and flags a difference.",
    )
    attachment_id = serializers.UUIDField(
        required=False, allow_null=True, help_text="A clean file of kind `pnl_attachment` that you uploaded."
    )
    notes = serializers.CharField(required=False, allow_blank=True, max_length=c.NOTES_MAX, default="")


class PnLAttachmentSerializer(serializers.Serializer[Data]):
    id = serializers.UUIDField()
    filename = serializers.CharField()


class FlagSerializer(serializers.Serializer[Data]):
    code = serializers.CharField(help_text="`net_mismatch`, `large_change` or `attachment_missing`.")
    detail = serializers.CharField()


class PnLReportSerializer(serializers.Serializer[Data]):
    id = serializers.UUIDField()
    startup_id = serializers.UUIDField()
    frequency = serializers.ChoiceField(choices=c.FREQUENCIES)
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    currency = serializers.CharField()
    revenue_minor = serializers.IntegerField()
    expenses_minor = serializers.IntegerField()
    net_profit_minor = serializers.IntegerField(help_text="Revenue minus expenses, computed by CrowdRaise.")
    status = serializers.ChoiceField(choices=c.REPORT_STATUSES)
    notes = serializers.CharField(allow_blank=True)
    attachment = PnLAttachmentSerializer(allow_null=True)
    submitted_at = serializers.DateTimeField()
    reported_net_minor = serializers.IntegerField(allow_null=True, help_text="Founder and admins only.")
    flags = FlagSerializer(many=True, help_text="Points an Admin will check. Empty for investors.")
    review_reason = serializers.CharField(allow_blank=True, help_text="Founder and admins only.")


class PnLListSerializer(serializers.Serializer[Data]):
    results = PnLReportSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class PnLDecisionSerializer(serializers.Serializer[Data]):
    decision = serializers.ChoiceField(choices=["accept", "reject"])
    reason = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="10 to 2000 characters; required to reject."
    )


# --- calculator (F02) ------------------------------------------------------------------------------------------------


class PricedRoundIn(serializers.Serializer[Data]):
    pre_money_valuation = _amount(min_value=1)
    investment_amount = _amount(min_value=1)
    shares_outstanding = shares_field(required=False, allow_null=True)


class SafeConversionIn(serializers.Serializer[Data]):
    investment_amount = _amount(min_value=1)
    valuation_cap = _amount(min_value=1, required=False, allow_null=True)
    discount_pct = pct_field(required=False, allow_null=True)
    next_round_pre_money = _amount(min_value=1)
    next_round_price = shares_field(help_text="Price of one share in the next round, in cents.")
    pre_money_shares = shares_field(
        required=False, allow_null=True, help_text="Shares before the round; needed with a valuation cap."
    )


class HolderSharesIn(serializers.Serializer[Data]):
    name = serializers.CharField(max_length=200)
    shares = DecimalText(min_value=Decimal(0))


class CapTableIn(serializers.Serializer[Data]):
    holders = HolderSharesIn(many=True)
    new_issuance = HolderSharesIn(required=False, allow_null=True)


class HolderPctIn(serializers.Serializer[Data]):
    id = serializers.CharField(max_length=200)
    pct = pct_field()


class DistributionIn(serializers.Serializer[Data]):
    net_profit = MinorField(min_value=-c.AMOUNT_MAX, max_value=c.AMOUNT_MAX)
    carry_forward = _amount(required=False, default=0)
    ratio_pct = pct_field()
    holders = HolderPctIn(many=True)


class PricedRoundOut(serializers.Serializer[Data]):
    pre_money_minor = serializers.IntegerField()
    investment_minor = serializers.IntegerField()
    post_money_minor = serializers.IntegerField()
    investor_pct = serializers.CharField()
    existing_pct = serializers.CharField()
    shares_outstanding = serializers.CharField(allow_null=True)
    price_per_share_minor = serializers.CharField(allow_null=True)
    new_shares = serializers.CharField(allow_null=True)
    shares_after = serializers.CharField(allow_null=True)


class SafeConversionOut(serializers.Serializer[Data]):
    investment_minor = serializers.IntegerField()
    valuation_cap_minor = serializers.IntegerField(allow_null=True)
    discount_pct = serializers.CharField(allow_null=True)
    next_round_pre_money_minor = serializers.IntegerField()
    next_round_price_minor = serializers.CharField()
    pre_money_shares = serializers.CharField(allow_null=True)
    cap_price_minor = serializers.CharField(allow_null=True)
    discounted_price_minor = serializers.CharField(allow_null=True)
    conversion_price_minor = serializers.CharField()
    rule = serializers.ChoiceField(choices=["cap", "discount", "round_price"])
    shares = serializers.CharField()
    value_at_round_price_minor = serializers.CharField()
    ownership_pct = serializers.CharField(allow_null=True)


class CapTableRowOut(serializers.Serializer[Data]):
    name = serializers.CharField()
    shares_before = serializers.CharField()
    pct_before = serializers.CharField()
    shares_after = serializers.CharField()
    pct_after = serializers.CharField()


class CapTableOut(serializers.Serializer[Data]):
    total_before = serializers.CharField()
    total_after = serializers.CharField()
    rows = CapTableRowOut(many=True)


class CalcAllocationOut(serializers.Serializer[Data]):
    id = serializers.CharField()
    pct = serializers.CharField()
    exact_amount = serializers.CharField()
    amount_minor = serializers.IntegerField()


class CalcDistributionOut(serializers.Serializer[Data]):
    net_profit_minor = serializers.IntegerField()
    carry_forward_minor = serializers.IntegerField()
    profit_after_losses_minor = serializers.IntegerField()
    ratio_pct = serializers.CharField()
    distributable_exact = serializers.CharField()
    total_minor = serializers.IntegerField()
    carry_forward_after_minor = serializers.IntegerField()
    allocations = CalcAllocationOut(many=True)


def _shares(value: Decimal | int | None) -> str | None:
    """Share counts without a tail of zeros."""
    if value is None:
        return None
    text = format(Decimal(value).quantize(Decimal(1).scaleb(-10), rounding=ROUND_HALF_UP), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _priced_round(data: dict[str, Any]) -> dict[str, Any]:
    r = calculator.priced_round(data["pre_money_valuation"], data["investment_amount"], data.get("shares_outstanding"))
    return {
        "pre_money_minor": r.pre_money_minor,
        "investment_minor": r.investment_minor,
        "post_money_minor": r.post_money_minor,
        "investor_pct": places(r.investor_pct, 6),
        "existing_pct": places(r.existing_pct, 6),
        "shares_outstanding": _shares(r.shares_outstanding),
        "price_per_share_minor": places(r.price_per_share_minor, 10),
        "new_shares": _shares(r.new_shares),
        "shares_after": _shares(r.shares_after),
    }


def _safe_conversion(data: dict[str, Any]) -> dict[str, Any]:
    r = calculator.safe_conversion(
        data["investment_amount"],
        data["next_round_pre_money"],
        data["next_round_price"],
        valuation_cap_minor=data.get("valuation_cap"),
        discount_pct=data.get("discount_pct"),
        pre_money_shares=data.get("pre_money_shares"),
    )
    return {
        "investment_minor": r.investment_minor,
        "valuation_cap_minor": r.valuation_cap_minor,
        "discount_pct": places(r.discount_pct, 6),
        "next_round_pre_money_minor": r.next_round_pre_money_minor,
        "next_round_price_minor": places(r.next_round_price_minor, 10),
        "pre_money_shares": _shares(r.pre_money_shares),
        "cap_price_minor": places(r.cap_price_minor, 10),
        "discounted_price_minor": places(r.discounted_price_minor, 10),
        "conversion_price_minor": places(r.conversion_price_minor, 10),
        "rule": r.rule,
        "shares": _shares(r.shares),
        "value_at_round_price_minor": places(r.value_at_round_price_minor, 10),
        "ownership_pct": places(r.ownership_pct, 6),
    }


def _cap_table(data: dict[str, Any]) -> dict[str, Any]:
    issue = data.get("new_issuance")
    r = calculator.cap_table(
        [(h["name"], h["shares"]) for h in data["holders"]], (issue["name"], issue["shares"]) if issue else None
    )
    return {
        "total_before": _shares(r.total_before),
        "total_after": _shares(r.total_after),
        "rows": [
            {
                "name": row.name,
                "shares_before": _shares(row.shares_before),
                "pct_before": places(row.pct_before, 6),
                "shares_after": _shares(row.shares_after),
                "pct_after": places(row.pct_after, 6),
            }
            for row in r.rows
        ],
    }


def _distribution(data: dict[str, Any]) -> dict[str, Any]:
    r = calculator.distribution(
        data["net_profit"],
        data["carry_forward"],
        data["ratio_pct"],
        [(h["id"], h["pct"]) for h in data["holders"]],
    )
    return {
        "net_profit_minor": r.net_profit_minor,
        "carry_forward_minor": r.carry_forward_minor,
        "profit_after_losses_minor": r.profit_after_losses_minor,
        "ratio_pct": places(r.ratio_pct, 6),
        "distributable_exact": places(r.distributable_exact, 10),
        "total_minor": r.total_minor,
        "carry_forward_after_minor": r.carry_forward_after_minor,
        "allocations": [
            {
                "id": row.id,
                "pct": places(row.pct, 6),
                "exact_amount": places(row.exact_amount, 10),
                "amount_minor": row.amount_minor,
            }
            for row in r.rows
        ],
    }


# mode -> (input serializer, function on validated data, output serializer)
CALCULATOR_MODES: dict[str, tuple[type[serializers.Serializer[Data]], Any, type[serializers.Serializer[Data]]]] = {
    "priced_round": (PricedRoundIn, _priced_round, PricedRoundOut),
    "safe_conversion": (SafeConversionIn, _safe_conversion, SafeConversionOut),
    "cap_table": (CapTableIn, _cap_table, CapTableOut),
    "distribution": (DistributionIn, _distribution, CalcDistributionOut),
}


# --- distributions (F03 to F06) --------------------------------------------------------------------------------------


class AllocationHoldSerializer(serializers.Serializer[Data]):
    """Why a payment waits for a review. The founder and admins see the reason; an investor only their own words."""

    id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=c.SOURCES, allow_null=True)
    reason = serializers.CharField(allow_blank=True)
    created_at = serializers.DateTimeField()


class AllocationSerializer(serializers.Serializer[Data]):
    id = serializers.UUIDField()
    contract_id = serializers.UUIDField()
    investor_id = serializers.UUIDField()
    investor_name = serializers.CharField()
    instrument = serializers.CharField(allow_blank=True)
    share_pct = serializers.CharField(help_text="The contract's equity or revenue share percentage.")
    ratio_pct = serializers.CharField(allow_null=True, help_text="Equity only: the part of the profit paid out.")
    amount_minor = serializers.IntegerField()
    status = serializers.ChoiceField(choices=c.ALLOCATION_STATUSES)
    waiting_reason = serializers.CharField(
        allow_blank=True,
        help_text="Why a pending payment waits, e.g. `no_active_payout_account` or `payout_account_change_hold`.",
    )
    sent_at = serializers.DateTimeField(allow_null=True)
    can_challenge = serializers.BooleanField(help_text="The signed-in investor can still question this payment.")
    holds = AllocationHoldSerializer(many=True)


class DistributionRefundSerializer(serializers.Serializer[Data]):
    id = serializers.UUIDField()
    amount_minor = serializers.IntegerField()
    status = serializers.ChoiceField(choices=c.REFUND_STATUSES)
    created_at = serializers.DateTimeField()


class DistributionRowSerializer(serializers.Serializer[Data]):
    """Totals and the payment are null for an investor, who sees only their own `my_amount_minor`."""

    id = serializers.UUIDField()
    startup_id = serializers.UUIDField()
    startup_name = serializers.CharField()
    pnl_report_id = serializers.UUIDField()
    frequency = serializers.ChoiceField(choices=c.FREQUENCIES)
    period_start = serializers.DateField()
    period_end = serializers.DateField()
    currency = serializers.CharField()
    status = serializers.ChoiceField(choices=c.STATUSES)
    created_at = serializers.DateTimeField()
    completed_at = serializers.DateTimeField(allow_null=True)
    viewer_role = serializers.ChoiceField(choices=["founder", "investor", "admin"])
    distributable_minor = serializers.IntegerField(allow_null=True)
    my_amount_minor = serializers.IntegerField(allow_null=True)


class DistributionListSerializer(serializers.Serializer[Data]):
    results = DistributionRowSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class DistributionPaymentSerializer(serializers.Serializer[Data]):
    """The founder's payment."""

    processing_cost_minor = serializers.IntegerField(help_text="Bank processing cost added to the distribution.")
    total_due_minor = serializers.IntegerField()
    url = serializers.CharField(allow_blank=True)
    expires_at = serializers.DateTimeField(allow_null=True)
    processing = serializers.BooleanField(help_text="The bank debit started and is not finished.")
    failure = serializers.CharField(allow_blank=True)


class DistributionDetailSerializer(DistributionRowSerializer):
    challenge_ends_at = serializers.DateTimeField()
    approved_at = serializers.DateTimeField(allow_null=True)
    funded_at = serializers.DateTimeField(allow_null=True)
    payment = DistributionPaymentSerializer(allow_null=True)
    workings = serializers.DictField(allow_null=True, help_text="How the total was worked out. Null for an investor.")
    allocations = AllocationSerializer(many=True)
    refunds = DistributionRefundSerializer(many=True)


class ChallengeSerializer(serializers.Serializer[Data]):
    reason = serializers.CharField(help_text="What looks wrong, 20 to 2000 characters.")


# --- reconciliation (F07) --------------------------------------------------------------------------------------------


class MismatchSerializer(serializers.Serializer[Data]):
    account = serializers.CharField(help_text="A financial account id, or `platform:USD`.")
    ledger_minor = serializers.IntegerField(required=False)
    provider_minor = serializers.IntegerField(required=False)
    error = serializers.CharField(required=False, help_text="The provider could not answer.")


class ReconciliationRunSerializer(serializers.Serializer[Data]):
    id = serializers.UUIDField()
    run_date = serializers.DateField()
    trigger = serializers.ChoiceField(choices=c.TRIGGERS)
    status = serializers.ChoiceField(choices=c.RUN_STATUSES)
    checked = serializers.IntegerField()
    skipped = serializers.IntegerField(help_text="Balances with money moving at that moment; the next run checks them.")
    mismatches = MismatchSerializer(many=True)
    finished_at = serializers.DateTimeField()


class ReconciliationListSerializer(serializers.Serializer[Data]):
    results = ReconciliationRunSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)
