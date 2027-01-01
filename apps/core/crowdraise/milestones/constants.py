"""Milestone constants (MILE-F01)."""

PENDING = "pending"
SUBMITTED = "submitted"
APPROVED = "approved"
REJECTED = "rejected"
ESCALATED = "escalated"
RELEASED = "released"
PARTIALLY_RELEASED = "partially_released"
REFUNDED = "refunded"
STATUSES = (PENDING, SUBMITTED, APPROVED, REJECTED, ESCALATED, RELEASED, PARTIALLY_RELEASED, REFUNDED)
# Nothing more can be released or overdue once a milestone is in one of these.
CLOSED = (RELEASED, REFUNDED)

MAX_SEQ = 24
TITLE_MAX = 120
DESCRIPTION_MAX = 500

# MILE-A2: a lump-sum deal without milestones gets one milestone for the whole investment.
FULL_RELEASE_TITLE = "Full release"
DEFAULT_DUE_DAYS = 90  # when the contract has no term end date either

# MILE-A3: an invalid schedule holds the contract with FUND's source (CNTR has no `milestones` source).
HOLD_SOURCE = "funding"
SCHEDULE_INVALID_REASON = "milestone_schedule_invalid"
ADMIN_ALERT_AREA = "contracts"

# Who may read a contract's milestones besides its two parties.
ADMIN_READ_AREAS = frozenset({"contracts", "monitoring"})

# MILE-F02: evidence submission (module rule 1).
SUBMITTABLE = (PENDING, REJECTED, PARTIALLY_RELEASED)  # F10: a partially released rest can be resubmitted
EVIDENCE_TEXT_MIN = 20
EVIDENCE_TEXT_MAX = 5000
EVIDENCE_MAX_DOCUMENTS = 10
EVIDENCE_KIND = "milestone_evidence"
EVIDENCE_ADMIN_AREAS = frozenset({"contracts", "disputes"})

# MILE-F03: decisions and escalation (module rules 2, 3).
APPROVE = "approve"
REJECT = "reject"
DECISIONS = (APPROVE, REJECT)
REASON_MIN = 10
REASON_MAX = 1000
ESCALATION_AREA = "contracts"

# MILE-F04: founder payout accounts (spec §8 M8.3).
PAYOUT_PENDING = "pending"
PAYOUT_ACTIVE = "active"
PAYOUT_RESTRICTED = "restricted"
PAYOUT_ACCOUNT_STATUSES = (PAYOUT_PENDING, PAYOUT_ACTIVE, PAYOUT_RESTRICTED)
PAYOUT_PROVIDERS = ("fake", "stripe")
PAYOUT_ACCOUNT_KIND = "startup"
PAYOUT_ACCOUNT_KINDS = {"founder": "startup", "investor": "investor"}  # role -> provider account kind (DIST-F06)
PAYOUT_SETTINGS_PATH = "/settings/payouts"

# MILE-F05: releases and payouts (module rules 4 and 10, MILE-A4 … A9).
RELEASE_PENDING = "pending"
RELEASE_POSTED = "posted"
RELEASE_TRANSFERRED = "transferred"
RELEASE_PAID_OUT = "paid_out"
RELEASE_FAILED = "failed"
RELEASE_REVERSED = "reversed"
RELEASE_STATUSES = (
    RELEASE_PENDING,
    RELEASE_POSTED,
    RELEASE_TRANSFERRED,
    RELEASE_PAID_OUT,
    RELEASE_FAILED,
    RELEASE_REVERSED,
)
PAYOUT_SENT = "sent"
PAYOUT_PAID = "paid"
PAYOUT_FAILED = "failed"
PAYOUT_REVERSED = "reversed"
PAYOUT_STATUSES = (PAYOUT_PENDING, PAYOUT_SENT, PAYOUT_PAID, PAYOUT_FAILED, PAYOUT_REVERSED)

# Waiting reasons (MILE-A6, A8, A9).
WAIT_FUNDS_NOT_MOVED = "funds_not_moved"
WAIT_NO_ACTIVE_PAYOUT_ACCOUNT = "no_active_payout_account"
WAIT_FOUNDER_SUSPENDED = "founder_suspended"
WAIT_ACCOUNT_SUSPENDED = "account_suspended"  # the same for investors (DIST-F06)
# What a payout pays (DIST-F06). MILE's own payouts are `release`; the others name their row in `source_id`.
SOURCE_RELEASE, SOURCE_DISTRIBUTION, SOURCE_SELLER = "release", "distribution", "seller_earning"
PAYOUT_SOURCES = (SOURCE_RELEASE, SOURCE_DISTRIBUTION, SOURCE_SELLER)
WAIT_NOT_AUTHORIZED = "not_authorized"  # stored as "not_authorized:<reasons>"

# Money retries (MILE-A7): one executor for kind `payout`, dispatched on `ref_type`.
RETRY_KIND = "payout"
REF_RELEASE_TRANSFER = "release_transfer"
REF_RELEASE_FEE_MOVE = "release_fee_move"
REF_PAYOUT = "payout"
AUTO_ATTEMPTS = 2  # the first try plus one automatic retry (A-23)
PAYOUTS_ADMIN_AREA = "payouts"
STUCK_MINUTES = 10  # the sweep picks up rows untouched this long

# MILE-F07: completion results (module rule F07, MILE-A16).
COMPLETED = "completed"
NOT_ACTIVE = "not_active"
MILESTONES_OPEN = "milestones_open"
TERM_NOT_ENDED = "term_not_ended"
ON_HOLD = "on_hold"
DISPUTE_OPEN = "dispute_open"
HELD_BALANCE_NONZERO = "held_balance_nonzero"
NO_MILESTONES = "no_milestones"
COMPLETION_RESULTS = (
    COMPLETED,
    NOT_ACTIVE,
    MILESTONES_OPEN,
    TERM_NOT_ENDED,
    ON_HOLD,
    DISPUTE_OPEN,
    HELD_BALANCE_NONZERO,
    NO_MILESTONES,
)
COMPLETION_ALERT_AREA = "monitoring"

# MILE-F10: milestone and release disputes (module rules 7 and 8, MILE-A12, A13).
DISPUTE_WINDOW_DAYS = 14
DISPUTABLE_DECIDED = (APPROVED, REJECTED, RELEASED, PARTIALLY_RELEASED)
WAIT_RELEASE_DISPUTE_OPEN = "release_dispute_open"
SUBJECT_MILESTONE = "milestone"
SUBJECT_RELEASE = "release"
OUTCOME_FULL_RELEASE = "full_release"
OUTCOME_PARTIAL_RELEASE = "partial_release"
OUTCOME_REFUND = "refund"
OUTCOME_EXTENSION = "extension"
OUTCOME_CONTINUE = "continue"
OUTCOME_TERMINATE = "terminate"
OUTCOMES = (
    OUTCOME_FULL_RELEASE,
    OUTCOME_PARTIAL_RELEASE,
    OUTCOME_REFUND,
    OUTCOME_EXTENSION,
    OUTCOME_CONTINUE,
    OUTCOME_TERMINATE,
)
MILESTONE_ONLY_OUTCOMES = (OUTCOME_PARTIAL_RELEASE, OUTCOME_EXTENSION)
DISPUTE_RETRY_KIND = "dispute_apply"
REF_DISPUTE = "dispute"
DISPUTE_REFUND_REASON = "dispute_decision"

# MILE-F11: payout account changes and the release hold (module rule 11, MILE-A9).
WAIT_PAYOUT_ACCOUNT_CHANGE_HOLD = "payout_account_change_hold"
CHANGE_SOURCE_PROVIDER = "provider_event"
CHANGE_SOURCE_FOUNDER = "founder_edit"
CHANGE_SOURCES = (CHANGE_SOURCE_PROVIDER, CHANGE_SOURCE_FOUNDER)
FOUNDER_EDIT_WINDOW_MINUTES = 60
HOLD_SETTING = "payout_change_hold_hours"

# DIST-A18: `Payout.source`, and the reason a suspended non-founder's payout waits.
SOURCE_RELEASE, SOURCE_DISTRIBUTION, SOURCE_SELLER_EARNING = "release", "distribution", "seller_earning"
PAYOUT_SOURCES = (SOURCE_RELEASE, SOURCE_DISTRIBUTION, SOURCE_SELLER_EARNING)
WAIT_ACCOUNT_SUSPENDED = "account_suspended"
