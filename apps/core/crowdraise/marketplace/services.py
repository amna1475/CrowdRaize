"""Seller listings (MKT-F01). The listing row is the seller's working copy; buyers see `published_version` only."""

import uuid
from typing import Any

import structlog
from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from crowdraise.accounts.models import User, UserStatus
from crowdraise.audit import services as audit
from crowdraise.files import storage
from crowdraise.files.models import Document
from crowdraise.marketplace import constants as c
from crowdraise.marketplace.models import (
    AgentListing,
    AgentPackage,
    Delivery,
    HostedAgentDefinition,
    ListingStatus,
)
from crowdraise.platform.errors import DomainError

logger = structlog.get_logger(__name__)

LOCKED = (ListingStatus.PENDING_REVIEW, ListingStatus.SUSPENDED)
SUBMITTABLE = (ListingStatus.DRAFT, ListingStatus.REJECTED, ListingStatus.UNPUBLISHED, ListingStatus.PUBLISHED)
SCALARS = (
    "title", "category", "description", "inputs_schema", "outputs_schema", "delivery", "price_minor",
    "per_run_fee_minor", "currency",
)  # fmt: skip
UNREADABLE = (Document.ScanStatus.INFECTED, Document.ScanStatus.ERROR)


def _invalid(fields: dict[str, list[str]]) -> DomainError:
    return DomainError("validation_error", "Invalid input.", 400, {"fields": fields})


def _illegal(listing: AgentListing, to: str, message: str) -> DomainError:
    return DomainError("invalid_status_transition", message, 409, {"from": listing.status, "to": to})


# --- Reading ------------------------------------------------------------------------------------------------------


def seller_listings(seller: User) -> QuerySet[AgentListing]:
    return AgentListing.objects.filter(seller=seller).select_related("published_version")


def get_owned(seller: User, listing_id: Any) -> AgentListing:
    """The seller's listing, or 404 (also for another seller's, so its existence is not revealed)."""
    try:
        pk = uuid.UUID(str(listing_id))
    except ValueError:
        raise DomainError("not_found", "Not found.", 404) from None
    listing = seller_listings(seller).select_related("hosted", "package__document").filter(pk=pk).first()
    if listing is None:
        raise DomainError("not_found", "Not found.", 404)
    return listing


def _locked(seller: User, listing_id: Any) -> AgentListing:
    """`get_owned`, with the row locked until the transaction ends."""
    listing = get_owned(seller, listing_id)
    if not AgentListing.objects.select_for_update().filter(pk=listing.pk).exists():
        raise DomainError("not_found", "Not found.", 404)
    return get_owned(seller, listing.pk)  # read again: it may have changed while we waited for the lock


def hosted_of(listing: AgentListing) -> HostedAgentDefinition | None:
    return getattr(listing, "hosted", None)


def package_of(listing: AgentListing) -> AgentPackage | None:
    return getattr(listing, "package", None)


def content_of(listing: AgentListing) -> dict[str, Any]:
    """The snapshot stored in `AgentListingVersion.content`. It holds the system prompt: never show it to a buyer."""
    hosted = hosted_of(listing)
    return {
        "title": listing.title,
        "category": listing.category,
        "description": listing.description,
        "inputs_schema": listing.inputs_schema,
        "outputs_schema": listing.outputs_schema,
        "sample_results": listing.sample_results,
        "delivery": listing.delivery,
        "hosted": None
        if hosted is None
        else {
            "system_prompt": hosted.system_prompt,
            "tools": hosted.tools,
            "model": hosted.model,
            "max_tokens_per_run": hosted.max_tokens_per_run,
        },
    }


def has_unpublished_changes(listing: AgentListing) -> bool:
    """True when the working copy differs from what buyers see (always true while nothing is on sale)."""
    live = listing.published_version
    if live is None:
        return True
    package = package_of(listing)
    return (
        live.content != content_of(listing)
        or (live.price_minor, live.per_run_fee_minor, live.currency)
        != (listing.price_minor, listing.per_run_fee_minor, listing.currency)
        or live.package_document_id != (package.document_id if package else None)
    )


def sample_image_on_sale(user: User, document: Document) -> bool:
    """File access rule: a sample image of a version on sale may be seen by any active user."""
    return (
        user.status == UserStatus.ACTIVE
        and AgentListing.objects.exclude(status=ListingStatus.SUSPENDED)
        .filter(published_version__content__sample_results__contains=[{"image_document": str(document.pk)}])
        .exists()
    )


# --- Checks -------------------------------------------------------------------------------------------------------


def _own_clean_file(seller: User, document_id: Any, field: str, kind: str, mimes: tuple[str, ...] = ()) -> Document:
    """The seller's own clean file of the right kind: 400 on `field` otherwise, 409 `file_not_ready` while scanning."""
    document = Document.objects.filter(pk=document_id, owner=seller, kind=kind, deleted_at__isnull=True).first()
    if document is None or (document.mime and mimes and document.mime not in mimes):
        raise _invalid({field: ["Choose a file of the right type that you uploaded."]})
    if document.scan_status in UNREADABLE:
        raise _invalid({field: ["This file did not pass the malware scan. Upload another one."]})
    return storage.require_clean(document.pk, seller)


def _clean_samples(seller: User, samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sample in samples:
        row: dict[str, Any] = {}
        if sample.get("text"):
            row["text"] = sample["text"]
        if sample.get("image_document"):
            image = _own_clean_file(seller, sample["image_document"], "sample_results", c.IMAGE_KIND, c.IMAGE_MIMES)
            row["image_document"] = str(image.pk)
        rows.append(row)
    return rows


def _check_money(listing: AgentListing) -> None:
    errors: dict[str, list[str]] = {}
    low = settings.MKT_MIN_PRICE_MINOR
    if listing.price_minor != 0 and not low <= listing.price_minor <= c.MAX_PRICE_MINOR:
        errors["price_minor"] = [f"Must be 0, or {low} to {c.MAX_PRICE_MINOR}."]
    fee = listing.per_run_fee_minor
    if fee != 0 and listing.delivery == Delivery.PORTABLE:
        errors["per_run_fee_minor"] = ["A portable agent has no per-run fee."]
    elif fee != 0 and not c.MIN_RUN_FEE_MINOR <= fee <= c.MAX_RUN_FEE_MINOR:
        errors["per_run_fee_minor"] = [f"Must be 0, or {c.MIN_RUN_FEE_MINOR} to {c.MAX_RUN_FEE_MINOR}."]
    if errors:
        raise _invalid(errors)


def check_files(listing: AgentListing) -> None:
    """The package and the sample images are still there and clean: a file can be removed or marked infected later."""
    package = package_of(listing)
    if package is not None:
        _own_clean_file(listing.seller, package.document_id, "package_document", c.PACKAGE_KIND)
    _clean_samples(listing.seller, listing.sample_results)


def _check_complete(listing: AgentListing) -> None:
    missing = [name for name in ("description", "inputs_schema", "outputs_schema") if not getattr(listing, name)]
    if listing.delivery == Delivery.HOSTED and hosted_of(listing) is None:
        missing.append("hosted")
    if listing.delivery == Delivery.PORTABLE and package_of(listing) is None:
        missing.append("package_document")
    if missing:
        raise _invalid({name: ["Add this before you submit the listing."] for name in missing})
    _check_money(listing)
    check_files(listing)


# --- Writing ------------------------------------------------------------------------------------------------------


def _apply(listing: AgentListing, data: dict[str, Any], seller: User) -> None:
    """Copy validated `data` onto the unsaved listing and check the result as a whole."""
    for name in SCALARS:
        if name in data:
            setattr(listing, name, data[name])
    if "hosted" in data and listing.delivery != Delivery.HOSTED:
        raise _invalid({"hosted": ["Only a hosted agent has these settings."]})
    if "package_document" in data and listing.delivery != Delivery.PORTABLE:
        raise _invalid({"package_document": ["Only a portable agent has a package."]})
    _check_money(listing)
    if "sample_results" in data:
        listing.sample_results = _clean_samples(seller, data["sample_results"])


def _save_delivery(listing: AgentListing, data: dict[str, Any], seller: User) -> None:
    """Write the hosted definition or the package, and drop what the other delivery type left behind."""
    if listing.delivery == Delivery.HOSTED:
        AgentPackage.objects.filter(listing=listing).delete()
        if "hosted" in data:
            HostedAgentDefinition.objects.update_or_create(listing=listing, defaults=dict(data["hosted"]))
        return
    HostedAgentDefinition.objects.filter(listing=listing).delete()
    if "package_document" in data:
        document = _own_clean_file(seller, data["package_document"], "package_document", c.PACKAGE_KIND)
        AgentPackage.objects.update_or_create(
            listing=listing, defaults={"document": document, "sha256": document.sha256}
        )


def _record(listing: AgentListing, action: str, seller: User, before: str | None = None) -> None:
    audit.record(
        actor=seller,
        action=action,
        target_type="agent_listing",
        target_id=listing.pk,
        before={"status": before} if before else None,
        after={"status": listing.status} if before else None,
    )
    logger.info(action, listing_id=str(listing.pk), status=listing.status)


@transaction.atomic
def create_listing(seller: User, data: dict[str, Any]) -> AgentListing:
    listing = AgentListing(seller=seller)
    _apply(listing, data, seller)
    listing.save(force_insert=True)
    _save_delivery(listing, data, seller)
    _record(listing, "marketplace.listing_created", seller)
    return get_owned(seller, listing.pk)


@transaction.atomic
def update_listing(seller: User, listing_id: Any, data: dict[str, Any], *, version: int) -> AgentListing:
    """Change the working copy. What is on sale stays as it is until an Admin approves the edit (MKT-A2)."""
    listing = _locked(seller, listing_id)
    if listing.status in LOCKED:
        raise DomainError("listing_locked", "This listing can't be edited right now.", 409, {"status": listing.status})
    _apply(listing, data, seller)
    listing.save_with_version(version, update_fields=[*SCALARS, "sample_results"])
    _save_delivery(listing, data, seller)
    return get_owned(seller, listing.pk)


@transaction.atomic
def delete_listing(seller: User, listing_id: Any) -> None:
    listing = _locked(seller, listing_id)
    if listing.status != ListingStatus.DRAFT or listing.versions.exists():
        raise DomainError(
            "listing_not_draft",
            "Only a draft that was never published can be deleted.",
            409,
            {"status": listing.status},
        )
    _record(listing, "marketplace.listing_deleted", seller)
    listing.delete()


@transaction.atomic
def submit_listing(seller: User, listing_id: Any) -> AgentListing:
    listing = _locked(seller, listing_id)
    to, before = ListingStatus.PENDING_REVIEW, listing.status
    if before not in SUBMITTABLE:
        raise _illegal(listing, to, "This listing can't be submitted right now.")
    if before == ListingStatus.PUBLISHED and not has_unpublished_changes(listing):
        raise _illegal(listing, to, "This listing has no changes to review.")
    _check_complete(listing)
    listing.status, listing.review_reason, listing.submitted_at = to, "", timezone.now()
    listing.save_with_version(listing.version, update_fields=["status", "review_reason", "submitted_at"])
    _record(listing, "marketplace.listing_submitted", seller, before)
    return listing


@transaction.atomic
def unpublish_listing(seller: User, listing_id: Any) -> AgentListing:
    """Take the listing off sale. The pointer is cleared so that submitting it again can't put the old version back on
    sale during the review; the version row stays, because buyers keep what they bought."""
    listing = _locked(seller, listing_id)
    to, before = ListingStatus.UNPUBLISHED, listing.status
    if before != ListingStatus.PUBLISHED:
        raise _illegal(listing, to, "Only a published listing can be unpublished.")
    listing.status, listing.published_version = to, None
    listing.save_with_version(listing.version, update_fields=["status", "published_version"])
    _record(listing, "marketplace.listing_unpublished", seller, before)
    return listing
