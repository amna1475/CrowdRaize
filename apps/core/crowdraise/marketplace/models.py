from typing import ClassVar

from django.conf import settings
from django.db import models

from crowdraise.marketplace import constants as c
from crowdraise.platform.models import BaseModel, VersionedModel


class ListingStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    PENDING_REVIEW = "pending_review", "Pending review"
    PUBLISHED = "published", "Published"
    REJECTED = "rejected", "Rejected"
    SUSPENDED = "suspended", "Suspended"
    UNPUBLISHED = "unpublished", "Unpublished"


class Category(models.TextChoices):
    SOCIAL_MEDIA = "social_media", "Social media"
    OUTREACH = "outreach", "Outreach"
    CUSTOMER_SUPPORT = "customer_support", "Customer support"
    CONTENT_GENERATION = "content_generation", "Content generation"
    OTHER = "other", "Other"


class Delivery(models.TextChoices):
    PORTABLE = "portable", "Portable"
    HOSTED = "hosted", "Hosted"


class AgentListing(VersionedModel):
    """The seller's working copy. Buyers only ever see `published_version`, which is on sale unless the listing is
    `suspended`; unpublishing clears it. `version` here only guards against lost updates: it is not the number of
    the published snapshot."""

    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="agent_listings")
    title = models.CharField(max_length=c.TITLE_MAX)
    category = models.CharField(max_length=20, choices=Category.choices)
    description = models.TextField(blank=True, default="")
    inputs_schema = models.JSONField(null=True, blank=True)
    outputs_schema = models.JSONField(null=True, blank=True)
    sample_results = models.JSONField(default=list, blank=True)  # [{"text"?, "image_document"?}]
    delivery = models.CharField(max_length=10, choices=Delivery.choices)
    price_minor = models.BigIntegerField(default=0)
    per_run_fee_minor = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=3, default=c.CURRENCY)
    status = models.CharField(max_length=16, choices=ListingStatus.choices, default=ListingStatus.DRAFT, db_index=True)
    review_reason = models.TextField(blank=True, default="")
    submitted_at = models.DateTimeField(null=True, blank=True)  # the last submission; orders the review queue
    published_version = models.ForeignKey(
        "marketplace.AgentListingVersion", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    rating_avg = models.DecimalField(max_digits=3, decimal_places=2, null=True, blank=True)
    rating_count = models.PositiveIntegerField(default=0)
    run_count = models.PositiveIntegerField(default=0)

    class Meta(VersionedModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(status__in=ListingStatus.values), name="marketplace_listing_status_valid"
            ),
            models.CheckConstraint(
                condition=models.Q(price_minor__gte=0, price_minor__lte=c.MAX_PRICE_MINOR),
                name="marketplace_listing_price_range",
            ),
            models.CheckConstraint(
                condition=models.Q(per_run_fee_minor=0)
                | models.Q(
                    delivery="hosted",
                    per_run_fee_minor__gte=c.MIN_RUN_FEE_MINOR,
                    per_run_fee_minor__lte=c.MAX_RUN_FEE_MINOR,
                ),
                name="marketplace_listing_run_fee_range",
            ),
        ]


class HostedAgentDefinition(BaseModel):
    class Model(models.TextChoices):
        STANDARD = "standard", "Standard"
        FAST = "fast", "Fast"

    listing = models.OneToOneField(AgentListing, on_delete=models.CASCADE, related_name="hosted")
    system_prompt = models.TextField()
    tools = models.JSONField(default=list, blank=True)
    model = models.CharField(max_length=10, choices=Model.choices)
    max_tokens_per_run = models.PositiveIntegerField()


class AgentPackage(BaseModel):
    listing = models.OneToOneField(AgentListing, on_delete=models.CASCADE, related_name="package")
    document = models.ForeignKey("files.Document", on_delete=models.PROTECT, related_name="+")
    sha256 = models.CharField(max_length=64)


class AgentListingVersion(BaseModel):
    """What a buyer bought (MKT-A2). Rows are created on approval (MKT-F02) and a database trigger refuses updates."""

    listing = models.ForeignKey(AgentListing, on_delete=models.PROTECT, related_name="versions")
    version = models.PositiveIntegerField()
    content = models.JSONField()  # `services.content_of(listing)`; includes the hosted system prompt
    package_document = models.ForeignKey(
        "files.Document", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    sha256 = models.CharField(max_length=64, blank=True, default="")
    price_minor = models.BigIntegerField()
    per_run_fee_minor = models.BigIntegerField()
    currency = models.CharField(max_length=3, default=c.CURRENCY)
    published_at = models.DateTimeField()

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["listing", "version"], name="marketplace_listing_version_unique")
        ]
