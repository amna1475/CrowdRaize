"""Admin review of listings (MKT-F02): nothing reaches buyers without a decision here."""

import uuid
from typing import Any

import structlog
from django.db import transaction
from django.db.models import Count, Max, Q, QuerySet
from django.utils import timezone

from crowdraise import events
from crowdraise.accounts.models import User, UserStatus
from crowdraise.audit import services as audit
from crowdraise.audit.pii import assert_no_pii
from crowdraise.auth.models import effective_permissions
from crowdraise.auth.permissions import admin_profile_of
from crowdraise.files.models import Document
from crowdraise.marketplace import constants as c
from crowdraise.marketplace import services
from crowdraise.marketplace.models import AgentListing, AgentListingVersion, ListingStatus
from crowdraise.notifications.services import notify
from crowdraise.platform.errors import DomainError
from crowdraise.platform.models import VersionConflict

logger = structlog.get_logger(__name__)

AREA = "marketplace"
EVENT = "marketplace.listing_decision"
APPROVE, REJECT, SUSPEND, REINSTATE = DECISIONS = ("approve", "reject", "suspend", "reinstate")
NEEDS_REASON = (REJECT, SUSPEND)
# decision -> (status it needs, status it gives)
TRANSITIONS: dict[str, tuple[str, str]] = {
    APPROVE: (ListingStatus.PENDING_REVIEW, ListingStatus.PUBLISHED),
    REJECT: (ListingStatus.PENDING_REVIEW, ListingStatus.REJECTED),
    SUSPEND: (ListingStatus.PUBLISHED, ListingStatus.SUSPENDED),
    REINSTATE: (ListingStatus.SUSPENDED, ListingStatus.PUBLISHED),
}
# A draft that was never submitted stays private to its seller.
REVIEWABLE = tuple(status for status in ListingStatus.values if status != ListingStatus.DRAFT)


def queue(status: str = ListingStatus.PENDING_REVIEW) -> QuerySet[AgentListing]:
    """Listings in `status`. The queue is worked oldest submission first."""
    return AgentListing.objects.filter(status=status).select_related("seller", "published_version")


def counts() -> dict[str, int]:
    """Figures for the Admin overview (ADMN-F01)."""
    return AgentListing.objects.aggregate(
        pending_review=Count("pk", filter=Q(status=ListingStatus.PENDING_REVIEW)),
        suspended=Count("pk", filter=Q(status=ListingStatus.SUSPENDED)),
    )


def get(listing_id: Any) -> AgentListing:
    """A listing that was submitted at least once, or 404."""
    try:
        pk = uuid.UUID(str(listing_id))
    except ValueError:
        raise DomainError("not_found", "Not found.", 404) from None
    listing = (
        AgentListing.objects.filter(pk=pk, status__in=REVIEWABLE)
        .select_related("seller", "published_version", "hosted", "package__document")
        .first()
    )
    if listing is None:
        raise DomainError("not_found", "Not found.", 404)
    return listing


def reviewer_can_see_image(user: User, document: Document) -> bool:
    """File access rule: an Admin with the marketplace area sees the sample images they have to judge."""
    profile = admin_profile_of(user)
    return (
        profile is not None
        and profile.deactivated_at is None
        and AREA in effective_permissions(profile)
        and AgentListing.objects.filter(status__in=REVIEWABLE)
        .filter(
            Q(sample_results__contains=[{"image_document": str(document.pk)}])
            | Q(published_version__content__sample_results__contains=[{"image_document": str(document.pk)}])
        )
        .exists()
    )


# --- Decisions ----------------------------------------------------------------------------------------------------


def _clean_reason(decision: str, reason: str) -> str:
    text = reason.strip()
    problem = ""
    if decision in NEEDS_REASON and not c.REASON_MIN <= len(text) <= c.REASON_MAX:
        problem = f"Enter {c.REASON_MIN} to {c.REASON_MAX} characters."
    elif len(text) > c.REASON_MAX:
        problem = f"Must be at most {c.REASON_MAX} characters."
    else:
        try:
            assert_no_pii(text)  # the reason goes to the audit log, which holds no personal data
        except ValueError:
            problem = "The reason must not contain an email address."
    if problem:
        raise DomainError("validation_error", "Invalid input.", 400, {"fields": {"reason": [problem]}})
    return text


def _check_still_approvable(listing: AgentListing) -> None:
    if listing.seller.status != UserStatus.ACTIVE:
        raise DomainError("seller_not_active", "The seller's account is not active.", 409)
    try:
        services.check_files(listing)
    except DomainError as exc:
        raise DomainError(
            "file_not_available", "A file of this listing is missing or not clean. Reject the listing.", 409
        ) from exc


def _publish(listing: AgentListing) -> AgentListingVersion:
    package = services.package_of(listing)
    latest = listing.versions.aggregate(latest=Max("version"))["latest"] or 0
    return AgentListingVersion.objects.create(
        listing=listing,
        version=latest + 1,
        content=services.content_of(listing),
        package_document=package.document if package else None,
        sha256=package.sha256 if package else "",
        price_minor=listing.price_minor,
        per_run_fee_minor=listing.per_run_fee_minor,
        currency=listing.currency,
        published_at=timezone.now(),
    )


@transaction.atomic
def decide(
    listing: AgentListing, decision: str, *, actor: User, reason: str = "", version: int | None = None
) -> AgentListing:
    """Apply an Admin decision. `version` is the `AgentListing.version` the Admin looked at: when given, a listing that
    has changed since (rejected by a colleague, edited and submitted again) is refused instead of approved unseen."""
    text = _clean_reason(decision, reason)
    AgentListing.objects.select_for_update().filter(pk=listing.pk).first()
    listing = get(listing.pk)
    needed, to = TRANSITIONS[decision]
    before = listing.status
    if before != needed:
        raise DomainError(
            "invalid_status_transition",
            f"This listing is {ListingStatus(before).label.lower()}, so you can't {decision} it.",
            409,
            {"from": before, "to": to},
        )
    if version is not None and version != listing.version:
        raise VersionConflict(listing.version)
    if decision == APPROVE:
        _check_still_approvable(listing)
        listing.published_version = _publish(listing)
    listing.status = to
    listing.review_reason = text if decision in NEEDS_REASON else ""
    listing.save_with_version(listing.version, update_fields=["status", "review_reason", "published_version"])
    _tell_seller(listing, decision)
    audit.record(
        actor=actor,
        action=f"marketplace.listing_{decision}",
        target_type="agent_listing",
        target_id=listing.pk,
        data={"version": _live_number(listing)},
        before={"status": before},
        after={"status": to},
        reason=text or None,
    )
    logger.info(EVENT, listing_id=str(listing.pk), decision=decision, version=_live_number(listing))
    return listing


def _live_number(listing: AgentListing) -> int | None:
    return listing.published_version.version if listing.published_version else None


def _tell_seller(listing: AgentListing, decision: str) -> None:
    payload = {"listing_id": str(listing.pk), "decision": decision, "version": _live_number(listing)}
    key = f"{EVENT}:{listing.pk}:{listing.version}"  # `version` grows with every write, so each decision has its own
    events.emit(EVENT, payload, dedupe_key=key)
    notify(
        listing.seller_id,
        EVENT,
        body=_message(listing, decision),
        payload=payload,
        path=f"/seller/listings/{listing.pk}",
        dedupe_key=key,
    )


def _message(listing: AgentListing, decision: str) -> str:
    try:
        assert_no_pii(listing.title)
        name = f'Your listing "{listing.title}"'
    except ValueError:  # notifications refuse email-like text, and a title must not block a decision
        name = "Your listing"
    if decision == APPROVE:
        return f"{name} was approved and is on sale."
    if decision == REINSTATE:
        return f"{name} is back on sale."
    if decision == SUSPEND:
        return f"{name} was suspended and is no longer on sale. Open it to read the reason."
    kept = " The version buyers see now stays on sale." if listing.published_version_id else ""
    return f"{name} was not approved. Open it to read the reason, then edit and submit it again.{kept}"
