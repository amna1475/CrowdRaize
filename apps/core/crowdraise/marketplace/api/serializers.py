from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from crowdraise.accounts.models import User
from crowdraise.marketplace import constants as c
from crowdraise.marketplace import review, schema_subset, services
from crowdraise.marketplace.models import (
    AgentListing,
    AgentListingVersion,
    AgentPackage,
    Category,
    Delivery,
    HostedAgentDefinition,
)

# --- Input --------------------------------------------------------------------------------------------------------


@extend_schema_field(OpenApiTypes.OBJECT)
class SubsetSchemaField(serializers.JSONField):
    """A JSON Schema inside `schema_subset`."""

    def to_internal_value(self, data: Any) -> Any:
        try:
            schema_subset.validate(data)
        except schema_subset.SchemaSubsetError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return data


class StrictSerializer(serializers.Serializer[Any]):
    """Refuses unknown fields, so a misspelt one is not silently ignored."""

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        if isinstance(data, dict):
            unknown = set(data) - set(self.fields)
            if unknown:
                raise serializers.ValidationError({str(name): ["Unknown field."] for name in sorted(unknown, key=str)})
        result: dict[str, Any] = super().to_internal_value(data)
        return result


class SampleResultSerializer(StrictSerializer):
    text = serializers.CharField(required=False, max_length=c.SAMPLE_TEXT_MAX)
    image_document = serializers.UUIDField(required=False, help_text="A clean PNG or JPEG upload of kind `other`.")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs:
            raise serializers.ValidationError("Add a text or an image.")
        return attrs


class HostedDefinitionInputSerializer(StrictSerializer):
    system_prompt = serializers.CharField(min_length=c.PROMPT_MIN, max_length=c.PROMPT_MAX)
    tools = serializers.ListField(child=serializers.ChoiceField(choices=c.TOOLS), max_length=len(c.TOOLS))
    model = serializers.ChoiceField(choices=HostedAgentDefinition.Model.choices)
    max_tokens_per_run = serializers.IntegerField(min_value=c.RUN_TOKENS_MIN, max_value=c.RUN_TOKENS_MAX)

    def validate_tools(self, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Each tool can be listed once.")
        return value


class ListingInputSerializer(StrictSerializer):
    """Price limits, the delivery rules and file checks need the whole listing, so they are in `services`."""

    title = serializers.CharField(min_length=c.TITLE_MIN, max_length=c.TITLE_MAX)
    category = serializers.ChoiceField(choices=Category.choices)
    delivery = serializers.ChoiceField(choices=Delivery.choices)
    description = serializers.CharField(required=False, allow_blank=True, max_length=c.DESCRIPTION_MAX)
    inputs_schema = SubsetSchemaField(required=False)
    outputs_schema = SubsetSchemaField(required=False)
    sample_results = serializers.ListField(child=SampleResultSerializer(), required=False, max_length=c.SAMPLES_MAX)
    price_minor = serializers.IntegerField(
        required=False,
        min_value=0,
        max_value=c.MAX_PRICE_MINOR,
        help_text="0 (free), or `MKT_MIN_PRICE_MINOR` to 1,000,000 cents.",
    )
    per_run_fee_minor = serializers.IntegerField(
        required=False,
        min_value=0,
        max_value=c.MAX_RUN_FEE_MINOR,
        help_text="0, or 10 to 100,000 cents. Hosted agents only.",
    )
    currency = serializers.ChoiceField(choices=[c.CURRENCY], required=False)
    hosted = HostedDefinitionInputSerializer(required=False, help_text="Hosted agents only; replaced as a whole.")
    package_document = serializers.UUIDField(
        required=False, help_text="Portable agents only: a clean upload of kind `agent_package`."
    )


class ListingPatchSerializer(ListingInputSerializer):
    title = serializers.CharField(required=False, min_length=c.TITLE_MIN, max_length=c.TITLE_MAX)
    category = serializers.ChoiceField(required=False, choices=Category.choices)
    delivery = serializers.ChoiceField(required=False, choices=Delivery.choices)
    version = serializers.IntegerField(min_value=1, help_text="The `version` you read; 409 when it has changed since.")


# --- Output -------------------------------------------------------------------------------------------------------


class PublishedVersionSerializer(serializers.ModelSerializer[AgentListingVersion]):
    class Meta:
        model = AgentListingVersion
        fields: tuple[str, ...] = ("version", "price_minor", "per_run_fee_minor", "currency", "published_at")
        read_only_fields: tuple[str, ...] = fields


class SellerListingCardSerializer(serializers.ModelSerializer[AgentListing]):
    published_version = PublishedVersionSerializer(
        read_only=True, allow_null=True, help_text="What buyers see now; null when nothing is on sale."
    )

    class Meta:
        model = AgentListing
        fields: tuple[str, ...] = (
            "id", "title", "category", "delivery", "status", "price_minor", "per_run_fee_minor", "currency",
            "review_reason", "published_version", "rating_avg", "rating_count", "run_count", "version", "created_at",
            "updated_at",
        )  # fmt: skip
        read_only_fields: tuple[str, ...] = fields


class SampleResultViewSerializer(serializers.Serializer[Any]):
    text = serializers.CharField(required=False)
    image_document = serializers.UUIDField(required=False)


class HostedDefinitionSerializer(serializers.ModelSerializer[HostedAgentDefinition]):
    tools = serializers.ListField(child=serializers.ChoiceField(choices=c.TOOLS), read_only=True)

    class Meta:
        model = HostedAgentDefinition
        fields = ("system_prompt", "tools", "model", "max_tokens_per_run")
        read_only_fields = fields


class PackageSerializer(serializers.ModelSerializer[AgentPackage]):
    document = serializers.UUIDField(source="document_id", read_only=True)
    filename = serializers.CharField(source="document.filename", read_only=True)
    size_bytes = serializers.IntegerField(source="document.size", read_only=True)
    scan_status = serializers.CharField(source="document.scan_status", read_only=True)

    class Meta:
        model = AgentPackage
        fields = ("document", "filename", "size_bytes", "sha256", "scan_status")
        read_only_fields = fields


class SellerListingSerializer(SellerListingCardSerializer):
    """The seller's own view: the only one that shows the system prompt and the package."""

    inputs_schema = serializers.DictField(read_only=True, allow_null=True)
    outputs_schema = serializers.DictField(read_only=True, allow_null=True)
    sample_results = SampleResultViewSerializer(many=True, read_only=True)
    hosted = serializers.SerializerMethodField()
    package = serializers.SerializerMethodField()
    has_unpublished_changes = serializers.SerializerMethodField(
        help_text="The listing differs from what buyers see (always true while nothing is on sale)."
    )

    class Meta(SellerListingCardSerializer.Meta):
        fields = (
            *SellerListingCardSerializer.Meta.fields,
            "description", "inputs_schema", "outputs_schema", "sample_results", "hosted", "package",
            "has_unpublished_changes",
        )  # fmt: skip
        read_only_fields = fields

    @extend_schema_field(HostedDefinitionSerializer(allow_null=True))
    def get_hosted(self, listing: AgentListing) -> Any:
        hosted = services.hosted_of(listing)
        return None if hosted is None else HostedDefinitionSerializer(hosted).data

    @extend_schema_field(PackageSerializer(allow_null=True))
    def get_package(self, listing: AgentListing) -> Any:
        package = services.package_of(listing)
        return None if package is None else PackageSerializer(package).data

    def get_has_unpublished_changes(self, listing: AgentListing) -> bool:
        return services.has_unpublished_changes(listing)


# --- MKT-F02: Admin review ----------------------------------------------------------------------------------------


class SellerSummarySerializer(serializers.ModelSerializer[User]):
    class Meta:
        model = User
        fields = ("id", "full_name", "status")
        read_only_fields = fields


class AdminListingCardSerializer(SellerListingCardSerializer):
    seller = SellerSummarySerializer(read_only=True)

    class Meta(SellerListingCardSerializer.Meta):
        fields = (*SellerListingCardSerializer.Meta.fields, "seller", "submitted_at")
        read_only_fields = fields


class PublishedVersionContentSerializer(PublishedVersionSerializer):
    content = serializers.DictField(
        read_only=True, help_text="The snapshot buyers have, with the same field names as the listing."
    )
    package_document = serializers.UUIDField(source="package_document_id", read_only=True, allow_null=True)

    class Meta(PublishedVersionSerializer.Meta):
        fields = (*PublishedVersionSerializer.Meta.fields, "content", "package_document", "sha256")
        read_only_fields = fields


class AdminListingSerializer(SellerListingSerializer):
    """Everything a reviewer compares: the submitted listing beside the version on sale."""

    seller = SellerSummarySerializer(read_only=True)
    published_version = PublishedVersionContentSerializer(read_only=True, allow_null=True)

    class Meta(SellerListingSerializer.Meta):
        fields = (*SellerListingSerializer.Meta.fields, "seller", "submitted_at")
        read_only_fields = fields


class DecisionSerializer(StrictSerializer):
    decision = serializers.ChoiceField(choices=review.DECISIONS)
    reason = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=c.REASON_MAX,
        help_text="10 to 2,000 characters, required to reject or suspend. The seller sees it.",
    )
    version = serializers.IntegerField(
        required=False,
        min_value=1,
        help_text="The listing's `version` you reviewed. Send it, so a listing changed since then is not approved.",
    )
