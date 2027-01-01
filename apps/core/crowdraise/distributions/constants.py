"""Fixed values of the DIST module."""

MONTHLY, QUARTERLY, ANNUALLY = "monthly", "quarterly", "annually"
FREQUENCIES = (MONTHLY, QUARTERLY, ANNUALLY)

PNL_SUBMITTED, PNL_ACCEPTED, PNL_REJECTED = "submitted", "accepted", "rejected"
PNL_STATUSES = (PNL_SUBMITTED, PNL_ACCEPTED, PNL_REJECTED)

COMPUTED, APPROVED, FUNDING = "computed", "approved", "funding"
EXECUTING, COMPLETED, PARTIALLY_FAILED, CANCELLED = "executing", "completed", "partially_failed", "cancelled"
DISTRIBUTION_STATUSES = (COMPUTED, APPROVED, FUNDING, EXECUTING, COMPLETED, PARTIALLY_FAILED, CANCELLED)

PENDING, HELD, SENT, FAILED = "pending", "held", "sent", "failed"
ALLOCATION_STATUSES = (PENDING, HELD, SENT, FAILED, CANCELLED)
FORMULA_VERSION = "m8.6-v1"

SCOPE_ALLOCATION, SCOPE_RELEASE, SCOPE_SELLER, SCOPE_USER = (
    "distribution_allocation",
    "release_payout",
    "seller_payout",
    "user",
)
HOLD_SCOPES = (SCOPE_ALLOCATION, SCOPE_RELEASE, SCOPE_SELLER, SCOPE_USER)
SOURCE_PNL_FLAG, SOURCE_CHALLENGE, SOURCE_DISPUTE = "pnl_flag", "investor_challenge", "dispute"
HOLD_SOURCES = (SOURCE_PNL_FLAG, SOURCE_CHALLENGE, SOURCE_DISPUTE, "suspension", "admin")
HOLD_ACTIVE, HOLD_RELEASED, HOLD_CORRECTED = "active", "released", "corrected"
HOLD_STATUSES = (HOLD_ACTIVE, HOLD_RELEASED, HOLD_CORRECTED)
WAIT_PAYOUT_HOLD = "payout_hold"

REFUND_PENDING, REFUND_SUCCEEDED, REFUND_FAILED = "pending", "succeeded", "failed"
REFUND_STATUSES = (REFUND_PENDING, REFUND_SUCCEEDED, REFUND_FAILED)
AUTO_ATTEMPTS = 2
REF_REFUND = "distribution_refund"
PAYMENT_KIND = "distribution"
REF_ALLOCATION = "distribution_allocation"
WAIT_NO_PAYOUT_ACCOUNT = "no_active_payout_account"
PAYABLE = (EXECUTING, PARTIALLY_FAILED, COMPLETED)  # distributions whose pending allocations can be sent
CLAIM_STALE_MINUTES = 10  # a transfer claim left by a dead worker can be taken again (same provider key)
REMIND_AFTER_DAYS, ESCALATE_AFTER_DAYS = 14, 30

ADMIN_AREA = "payouts"
MAX_AMOUNT_MINOR = 10**15
NOTES_MAX = 2000
REASON_MIN, REASON_MAX = 10, 2000
REMINDER_DAYS = (7, 1)

MONITORING_AREA = "monitoring"
RECONCILE_GRACE_MINUTES = 15
RUN_OK, RUN_MISMATCHES = "ok", "mismatches"
RUN_STATUSES = (RUN_OK, RUN_MISMATCHES)
RUN_TRIGGERS = ("beat", "command")
