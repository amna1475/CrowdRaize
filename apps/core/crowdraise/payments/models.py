from django.db import models

from crowdraise.platform.models import BaseModel


class PaymentEvent(BaseModel):
    """One verified provider webhook (FUND-F05). The unique `provider_event_id` makes every event apply once.

    No raw payload is stored: only its SHA-256, the ids and the amounts (no personal data).
    """

    provider = models.CharField(max_length=20)
    provider_event_id = models.CharField(max_length=100, unique=True)
    type = models.CharField(max_length=80)
    kind = models.CharField(max_length=30, blank=True, default="")
    contract_id = models.UUIDField(null=True, blank=True, db_index=True)
    phase_id = models.UUIDField(null=True, blank=True)
    payment_request_id = models.CharField(max_length=100, blank=True, default="")
    amount_minor = models.BigIntegerField(null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True, default="")
    fee_minor = models.BigIntegerField(null=True, blank=True)  # what the processor kept (DIST-F07 reconciliation)
    payload_hash = models.CharField(max_length=64)
    received_at = models.DateTimeField()
    processed_at = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=30, blank=True, default="")
    applied = models.BooleanField(default=False)
    unmatched_reason = models.CharField(max_length=30, blank=True, default="")
    journal_entry = models.ForeignKey(
        "ledger.JournalEntry", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )

    class Meta(BaseModel.Meta):
        indexes = [models.Index(fields=["result", "received_at"], name="payment_event_result_received")]

    def __str__(self) -> str:
        return f"PaymentEvent({self.provider_event_id}, {self.type}, {self.result})"
