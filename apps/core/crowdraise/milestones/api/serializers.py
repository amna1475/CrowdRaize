from typing import Any

from rest_framework import serializers


class EvidenceDocumentSerializer(serializers.Serializer[dict[str, object]]):
    id = serializers.UUIDField()
    filename = serializers.CharField()
    size_bytes = serializers.IntegerField()
    content_type = serializers.CharField()


class EvidenceSerializer(serializers.Serializer[dict[str, object]]):
    """What the founder submitted (MILE-F02). Download a document through `GET /files/{id}/download`."""

    text = serializers.CharField()
    documents = EvidenceDocumentSerializer(many=True)


class ReleaseSerializer(serializers.Serializer[dict[str, object]]):
    id = serializers.UUIDField()
    gross_minor = serializers.IntegerField()
    fee_minor = serializers.IntegerField(help_text="The 1% founder fee on this release, rounded half up.")
    net_minor = serializers.IntegerField()
    status = serializers.ChoiceField(choices=["pending", "posted", "transferred", "paid_out", "failed", "reversed"])
    waiting_reason = serializers.CharField(
        allow_blank=True, help_text="Why the release is waiting, e.g. `no_active_payout_account`; empty otherwise."
    )
    payout_status = serializers.ChoiceField(choices=["pending", "sent", "paid", "failed", "reversed"], allow_null=True)


class MilestoneSerializer(serializers.Serializer[dict[str, object]]):
    """One milestone of a contract. `founder_fee_minor` and `net_to_founder_minor` are for what is still unreleased,
    at the contract's frozen founder rate, rounded half up (the frontend shows them before approval)."""

    id = serializers.UUIDField()
    seq = serializers.IntegerField()
    title = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    status = serializers.CharField()
    currency = serializers.CharField()
    release_amount_minor = serializers.IntegerField()
    released_amount_minor = serializers.IntegerField()
    founder_fee_minor = serializers.IntegerField()
    net_to_founder_minor = serializers.IntegerField()
    due_at = serializers.DateTimeField()
    submitted_at = serializers.DateTimeField(allow_null=True)
    review_deadline_at = serializers.DateTimeField(allow_null=True)
    decided_at = serializers.DateTimeField(allow_null=True)
    decision_reason = serializers.CharField(allow_blank=True)
    evidence = EvidenceSerializer(allow_null=True, help_text="Null until the founder submits evidence (MILE-F02).")
    is_overdue = serializers.BooleanField()
    release = ReleaseSerializer(allow_null=True, help_text="The milestone's release once approved (MILE-F05).")
    payout_hold_until = serializers.DateTimeField(
        allow_null=True,
        help_text="End of the founder's payout hold after a bank account change (MILE-F11); null otherwise.",
    )


class MilestoneListSerializer(serializers.Serializer[dict[str, object]]):
    results = MilestoneSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class SubmitEvidenceSerializer(serializers.Serializer[dict[str, object]]):
    """Request body of `POST /milestones/{id}/submit`. Upload the files first (kind `milestone_evidence`) and wait
    until they are scanned clean."""

    text = serializers.CharField(help_text="What was done, 20 to 5000 characters.")
    document_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, max_length=10, help_text="0 to 10 clean evidence documents."
    )


class ApproveSerializer(serializers.Serializer[dict[str, object]]):
    reason = serializers.CharField(required=False, help_text="Optional note, 10 to 1000 characters.")


class RejectSerializer(serializers.Serializer[dict[str, object]]):
    reason = serializers.CharField(
        help_text="Why the evidence is not enough, 10 to 1000 characters. The founder sees it."
    )


class AdminDecisionSerializer(serializers.Serializer[dict[str, object]]):
    decision = serializers.ChoiceField(choices=["approve", "reject"])
    reason = serializers.CharField(help_text="Required, 10 to 1000 characters. Shown to the founder on a rejection.")


class EscalatedMilestoneSerializer(MilestoneSerializer):
    contract_id = serializers.UUIDField()
    startup_name = serializers.CharField()
    investor_id = serializers.UUIDField()
    founder_id = serializers.UUIDField()
    escalated_at = serializers.DateTimeField(allow_null=True)


class EscalatedMilestoneListSerializer(serializers.Serializer[dict[str, object]]):
    results = EscalatedMilestoneSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


# --- MILE-F04: founder payout accounts ---------------------------------------------------------------------------


class PayoutOnboardingSerializer(serializers.Serializer[dict[str, object]]):
    onboarding_url = serializers.URLField(help_text="The provider's hosted onboarding page; send the founder there.")
    status = serializers.ChoiceField(choices=["pending", "active", "restricted"])


class PayoutAccountSerializer(serializers.Serializer[dict[str, object]]):
    status = serializers.ChoiceField(
        choices=["pending", "active", "restricted"],
        help_text="`active`: payouts can be sent. `restricted`: the provider needs more from the founder.",
    )
    bank_last4 = serializers.CharField(allow_blank=True, help_text="Last four digits of the verified bank account.")
    onboarded_at = serializers.DateTimeField(allow_null=True)
    hold_until = serializers.DateTimeField(
        allow_null=True, help_text="End of a payout hold after a bank change (MILE-F11); null otherwise."
    )


# --- MILE-F05: payouts -------------------------------------------------------------------------------------------


class PayoutRowSerializer(serializers.Serializer[dict[str, object]]):
    id = serializers.UUIDField()
    source = serializers.ChoiceField(
        choices=["release", "distribution", "seller_earning"], help_text="What this payout pays (DIST-F06)."
    )
    distribution_id = serializers.UUIDField(allow_null=True, help_text="Set for a distribution payout.")
    amount_minor = serializers.IntegerField()
    currency = serializers.CharField()
    status = serializers.ChoiceField(choices=["pending", "sent", "paid", "failed", "reversed"])
    waiting_reason = serializers.CharField(
        allow_blank=True,
        help_text="Why a pending payout waits: `no_active_payout_account`, `founder_suspended`, "
        "`account_suspended`, `release_dispute_open`, `payout_hold` or `payout_account_change_hold`.",
    )
    contract_id = serializers.UUIDField(allow_null=True)
    milestone_seq = serializers.IntegerField(allow_null=True)
    sent_at = serializers.DateTimeField(allow_null=True)
    paid_at = serializers.DateTimeField(allow_null=True)


class PayoutListSerializer(serializers.Serializer[dict[str, object]]):
    results = PayoutRowSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class AdminPayoutRowSerializer(PayoutRowSerializer):
    recipient_id = serializers.UUIDField()
    release_id = serializers.UUIDField(allow_null=True)
    attempts = serializers.IntegerField()
    last_error = serializers.CharField(allow_blank=True)


class AdminPayoutListSerializer(serializers.Serializer[dict[str, object]]):
    results = AdminPayoutRowSerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


# --- MILE-F08: contract statement ----------------------------------------------------------------------------------


class StatementFeesSerializer(serializers.Serializer[dict[str, object]]):
    investor_minor = serializers.IntegerField(allow_null=True, help_text="Investor fees taken; null for the founder.")
    founder_minor = serializers.IntegerField(help_text="Founder fees taken from releases.")
    investor_refunded_minor = serializers.IntegerField(
        allow_null=True, help_text="Investor fees given back with refunds; null for the founder."
    )


class StatementEntrySerializer(serializers.Serializer[dict[str, object]]):
    entry_id = serializers.UUIDField()
    kind = serializers.CharField(help_text="Ledger entry kind, e.g. `payment_in`, `release`, `refund`, `payout`.")
    created_at = serializers.DateTimeField()
    amount_minor = serializers.IntegerField(
        help_text="Signed effect on the held payment (on the founder's payable balance for a payout)."
    )
    ref_type = serializers.CharField()
    ref_id = serializers.UUIDField(allow_null=True)

    def get_fields(self) -> dict[str, serializers.Field[Any, Any, Any, Any]]:
        # `label` would shadow `Field.label` as a class attribute, so it is added here.
        fields = super().get_fields()
        fields["label"] = serializers.CharField(help_text="Fixed text for the entry kind, e.g. `Milestone 1 release`.")
        return fields


class StatementEntriesSerializer(serializers.Serializer[dict[str, object]]):
    results = StatementEntrySerializer(many=True)
    next_cursor = serializers.CharField(allow_null=True)


class StatementSerializer(serializers.Serializer[dict[str, object]]):
    contract_id = serializers.UUIDField()
    currency = serializers.CharField()
    status = serializers.CharField()
    generated_at = serializers.DateTimeField()
    funded_minor = serializers.IntegerField(help_text="Paid in for the contract, net of returned payments.")
    held_balance_minor = serializers.IntegerField(help_text="What the held payment still holds.")
    released_gross_minor = serializers.IntegerField(help_text="Released for milestones, before the founder's fee.")
    fees = StatementFeesSerializer()
    paid_out_minor = serializers.IntegerField(help_text="Paid out to the founder's bank (confirmed).")
    refunded_minor = serializers.IntegerField()
    distributions_minor = serializers.IntegerField(help_text="Distributions received for the contract (0 for now).")
    entries = StatementEntriesSerializer()
    final = serializers.BooleanField(help_text="true: the totals are the frozen figures taken at completion.")
