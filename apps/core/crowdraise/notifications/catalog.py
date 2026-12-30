"""The notification catalogue (spec §11): every event type, its channels, whether it is mandatory and its title."""

from dataclasses import dataclass

IN_APP, EMAIL, PUSH = "in_app", "email", "push"
CHANNELS = (IN_APP, EMAIL, PUSH)


# Preference groups (PLAT-DELTA-01 D4): slug -> (title, event-type prefixes). A type belongs to the group that lists its
# prefix (the part before the first dot). `auth` is not in the delta table; it joins account_security with `user`.
CATEGORIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "account_security": ("Account & security", ("user", "auth", "security", "admin", "account", "payout_account")),
    "verification": ("Verification", ("verification", "accreditation")),
    "pitch_poc": ("Pitch & PoC", ("artifact", "poc", "startup", "match", "form_d")),
    "deals": ("Deals", ("deal",)),
    "contracts_payments": (
        "Contracts & payments",
        ("contract", "legal", "phase", "payment", "cooling_off", "transfer", "refund"),
    ),
    "milestones_distributions": ("Milestones & distributions", ("milestone", "release", "pnl", "distribution")),
    "disputes": ("Disputes", ("dispute",)),
    "integrations": ("Integrations", ("integration",)),
    "marketplace": ("Marketplace", ("marketplace", "purchase", "run", "payout")),
    "system": ("System", ("ai_budget", "ai", "job", "moderation", "settings", "reconciliation")),
}
_CATEGORY_BY_PREFIX = {prefix: slug for slug, (_, prefixes) in CATEGORIES.items() for prefix in prefixes}


def category_of(event_type: str) -> str:
    """The preference group of `event_type`; raises `KeyError` for a prefix no group lists."""
    return _CATEGORY_BY_PREFIX[event_type.split(".", 1)[0]]


@dataclass(frozen=True)
class EventSpec:
    title: str
    channels: frozenset[str]
    mandatory: bool = False
    category: str = ""

    @property
    def category_title(self) -> str:
        return CATEGORIES[self.category][0]


CATALOG: dict[str, EventSpec] = {}


def _add(types: str, titles: str, channels: str, mandatory: bool = False) -> None:
    """`types` and `titles` are `|`-separated and pair up one to one."""
    names, labels = types.split("|"), titles.split("|")
    assert len(names) == len(labels), types  # noqa: S101 - import-time table check
    for name, label in zip(names, labels, strict=True):
        CATALOG[name] = EventSpec(label, frozenset(channels.split(",")), mandatory, category_of(name))


_ALL = "in_app,email,push"
_add("user.email_verification", "Verify your email", "email", True)
_add("auth.already_registered", "You already have a CrowdRaise account", "email", True)
_add("verification.approved", "Your identity is verified", _ALL, True)
_add("verification.rejected", "Identity verification needs attention", _ALL, True)
_add("verification.document_requested", "More documents needed", _ALL, True)
_add("verification.review_pending", "Your verification is still in review", "in_app,email")
_add("artifact.ready", "Your document is ready", "in_app,push")
_add("artifact.failed", "Document generation failed", "in_app,push")
_add("artifact.flagged", "A document needs review", "in_app")
_add("form_d.reminder", "File Form D with the SEC", "in_app,email", True)
_add("poc.live", "Your PoC is live", "in_app,push")
_add("poc.spec_generated", "PoC spec generated", "in_app")
_add("poc.edit_accepted", "PoC edit accepted", "in_app")
_add("poc.quota_exceeded", "PoC quota reached", "in_app")
_add("poc.expiring", "Your PoC expires in 7 days", "in_app,email")
_add("poc.expired", "Your PoC has expired", "in_app,email")
_add("poc.taken_down", "Your PoC was taken down", "in_app,email", True)
_add(
    "poc.upgrade_approved|poc.upgrade_rejected|poc.upgrade_started|poc.upgrade_expired",
    "PoC upgrade approved|PoC upgrade rejected|PoC upgrade started|PoC upgrade expired",
    "in_app,email",
)
_add("startup.published", "A new startup matches your interests", "in_app,email")
_add("startup.member_invited", "You were added to a startup team", "in_app,email")
_add("match.high", "New match (80% or higher)", "in_app,email")
_add("deal.created", "New deal started", "in_app,push")
_add("deal.message", "New deal message", "in_app,push")
_add("deal.summary_ready", "Deal summary ready", _ALL)
_add("deal.summary_confirmed", "Deal summary confirmed", _ALL)
_add("contract.draft_ready", "Contract draft ready", _ALL, True)
_add("contract.sent_for_signature", "Contract sent for signature", _ALL, True)
_add("contract.changes_requested", "Contract changes requested", _ALL, True)
_add("contract.signed", "Contract signed", _ALL, True)
_add("contract.approved", "Contract version approved", "in_app,push")
_add("legal.briefing_ready", "Your contract briefing is ready", "in_app")
_add("contract.state_changed", "Contract status changed", "in_app,push")
_add("contract.termination_requested", "Contract termination requested", "in_app,push")
_add("contract.termination_expired", "Contract termination request expired", "in_app,push")
_add(
    "contract.termination_requested|contract.termination_expired",
    "Termination requested|Termination request expired",
    "in_app,push",
)
_add(
    "contract.held|contract.cleared|contract.returned",
    "Contract on hold|Contract hold cleared|Contract returned to parties",
    _ALL,
    True,
)
_add("phase.funding_instructions", "Funding instructions ready", _ALL, True)
_add("phase.due_reminder", "Payment due soon", _ALL, True)
_add("phase.overdue", "Payment overdue", _ALL, True)
_add("payment.succeeded|payment.failed", "Payment received|Payment failed", _ALL, True)
_add("payment.returned", "Payment returned by your bank", _ALL, True)  # FUND-F07
_add("payment.unmatched", "Unmatched payment needs review", "in_app,email")  # FUND-F07
_add("refund.completed", "Refund completed", _ALL, True)  # FUND-F09
_add("cooling_off.started|cooling_off.ended", "Cooling-off started|Cooling-off ended", "in_app,push")
_add(
    "milestone.due|milestone.overdue|milestone.submitted",
    "Milestone due|Milestone overdue|Milestone submitted",
    _ALL,
)
_add("milestone.approved|milestone.rejected", "Milestone approved|Milestone rejected", _ALL, True)
_add("release.completed", "Milestone release completed", _ALL, True)
_add("milestone.schedule_invalid", "Milestone schedule needs review", "in_app,email")  # MILE-F01
_add("milestone.escalated", "Milestone needs an Admin decision", "in_app,email")  # MILE-F03
_add("payout.failed", "Payout failed", "in_app,email", True)  # MILE-F05 (MILE-A14)
_add("pnl.due_reminder|pnl.submitted", "P&L report due|P&L report submitted", "in_app,email")
_add("pnl.rejected", "P&L report not accepted", "in_app,email")  # DIST-F01
_add("distribution.computed", "Distribution ready to review", "in_app,email")  # DIST-F03
_add("distribution.funding_reminder", "Distribution not paid yet", "in_app,email")  # DIST-F05
_add("distribution.completed", "Distribution completed", _ALL, True)
_add("payout_account.needed", "Set up your payout account", "in_app,email")  # DIST-F06
_add("reconciliation.mismatch", "Payment balances need a check", "in_app,email", True)  # DIST-F07
_add("transfer.failed", "Transfer failed", _ALL, True)
_add(
    "dispute.raised|dispute.resolved|dispute.response_requested|dispute.apply_failed",
    "Dispute raised|Dispute resolved|Dispute response requested|Dispute decision could not be applied",
    _ALL,
    True,
)
_add(
    "dispute.response_overdue|dispute.decision_overdue",
    "Dispute response overdue|Dispute decision overdue",
    "in_app,email",
)
_add("dispute.decision_pending_approval", "Dispute decision awaits second approval", "in_app")
_add(
    "integration.error|integration.token_expired|integration.paused|integration.resumed",
    "Integration error|Integration needs reconnecting|Integration paused|Integration resumed",
    "in_app,email",
)
_add("job.failed", "Background job failed", "in_app,email")
_add(
    "marketplace.listing_decision|purchase.completed|run.completed|run.failed|payout.sent",
    "Listing decision|Purchase completed|Run completed|Run failed|Payout sent",
    "in_app,email",
)
_add(
    "payout.held|payout.released|payout.corrected",
    "Payout on hold|Payout released|Payout corrected",
    "in_app,email",
    True,
)
_add("security.refresh_reuse|security.new_login", "Security alert: session reuse|New sign-in", "email", True)
_add("security.password_changed", "Your password was changed", "email", True)
_add("admin.2fa_locked", "Admin account locked", "email", True)
_add(
    "account.warned|account.suspended|account.reinstated",
    "Account warning|Account suspended|Account reinstated",
    "in_app,email",
    True,
)
_add("moderation.decided|moderation.appeal_decided", "Moderation decision|Appeal decision", "in_app,email")
_add("ai_budget.level_changed", "AI budget level changed", "in_app,email")
_add("ai.paused_notice", "AI features paused", "in_app")
_add("settings.changed", "Platform setting changed", "in_app,email", True)
_add(
    "accreditation.verified|accreditation.rejected",
    "Accreditation verified|Accreditation rejected",
    "in_app,email",
    True,
)
_add("accreditation.expiring", "Accreditation expires in 14 days", "in_app,email")
_add("payout_account.changed", "Payout account changed", "in_app,email", True)
