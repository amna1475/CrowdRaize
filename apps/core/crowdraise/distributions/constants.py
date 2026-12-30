"""Constants of the distributions app (DIST)."""

from datetime import timedelta

# --- P&L reports (F01) ---
MONTHLY, QUARTERLY, ANNUALLY = "monthly", "quarterly", "annually"
FREQUENCIES = (MONTHLY, QUARTERLY, ANNUALLY)
REPORT_SUBMITTED, REPORT_ACCEPTED, REPORT_REJECTED = "submitted", "accepted", "rejected"
REPORT_STATUSES = (REPORT_SUBMITTED, REPORT_ACCEPTED, REPORT_REJECTED)
ATTACHMENT_KIND = "pnl_attachment"
NOTES_MAX = 2000
AMOUNT_MAX = 10**15
REMINDER_DAYS = (7, 1)  # days before the due date (period end + PNL_GRACE_DAYS)
ADMIN_AREA = "payouts"  # DIST-A2
RECONCILE_AREA = "monitoring"
REASON_MIN, REASON_MAX = 10, 2000

# --- entitlements ---
EQUITY, REVENUE_SHARE = "equity", "revenue_share"

# --- distributions (F03, F05, F06) ---
FORMULA_VERSION = "m8.6-v1"
COMPUTED, APPROVED, FUNDING, EXECUTING = "computed", "approved", "funding", "executing"
COMPLETED, PARTIALLY_FAILED, CANCELLED = "completed", "partially_failed", "cancelled"
STATUSES = (COMPUTED, APPROVED, FUNDING, EXECUTING, COMPLETED, PARTIALLY_FAILED, CANCELLED)
UNPAID = (COMPUTED, APPROVED, FUNDING)  # the founder's money has not arrived
FUNDED = (EXECUTING, PARTIALLY_FAILED, COMPLETED)  # it has: allocations can be sent

A_PENDING, A_HELD, A_SENT, A_FAILED, A_CANCELLED = "pending", "held", "sent", "failed", "cancelled"
ALLOCATION_STATUSES = (A_PENDING, A_HELD, A_SENT, A_FAILED, A_CANCELLED)
HOLDABLE = (A_PENDING, A_HELD, A_FAILED)

# --- holds (F04) ---
SCOPE_ALLOCATION, SCOPE_RELEASE, SCOPE_SELLER, SCOPE_USER = (
    "distribution_allocation",
    "release_payout",
    "seller_payout",
    "user",
)
SCOPES = (SCOPE_ALLOCATION, SCOPE_RELEASE, SCOPE_SELLER, SCOPE_USER)
SRC_FLAG, SRC_CHALLENGE, SRC_DISPUTE, SRC_SUSPENSION, SRC_ADMIN = (
    "pnl_flag",
    "investor_challenge",
    "dispute",
    "suspension",
    "admin",
)
SOURCES = (SRC_FLAG, SRC_CHALLENGE, SRC_DISPUTE, SRC_SUSPENSION, SRC_ADMIN)
HOLD_ACTIVE, HOLD_RELEASED, HOLD_CORRECTED = "active", "released", "corrected"
HOLD_STATUSES = (HOLD_ACTIVE, HOLD_RELEASED, HOLD_CORRECTED)
CHALLENGE_MIN, CHALLENGE_MAX = 20, 2000
WINDOW_SETTING = "dispute_window_days"
SUBJECT_PAYOUT = "payout"
WAIT_PAYOUT_HOLD = "payout_hold"

# --- founder payment (F05) ---
WEBHOOK_KIND = "distribution"
FUNDING_METHOD = "ach_debit"
REQUEST_REUSE_MARGIN = timedelta(minutes=5)
REFUND_PENDING, REFUND_SUCCEEDED, REFUND_FAILED = "pending", "succeeded", "failed"
REFUND_STATUSES = (REFUND_PENDING, REFUND_SUCCEEDED, REFUND_FAILED)
REF_REFUND = "distribution_refund"
REF_ALLOCATION = "distribution_allocation"
FOUNDER_REMINDER_DAYS, ADMIN_ALERT_DAYS = 14, 30

# --- batch (F06) ---
AUTO_ATTEMPTS = 2  # the first try plus one automatic retry (A-23)
CLAIM_STALE = timedelta(minutes=10)  # a worker that died in the middle of a transfer
WAIT_NO_ACCOUNT = "no_active_payout_account"
ACCOUNT_NOTICE_EVERY = timedelta(days=7)
PAYOUT_SOURCE = "distribution"

# --- reconciliation (F07) ---
RUN_OK, RUN_MISMATCHES = "ok", "mismatches"
RUN_STATUSES = (RUN_OK, RUN_MISMATCHES)
TRIGGERS = ("beat", "command")
RECENT = timedelta(minutes=15)  # DIST-A23
