"""MKT-F01 seller listings: MKT-T01 to T09 of docs/17-mkt/tests/README.md, plus the rules around them."""

import json
import threading
import uuid
from typing import Any

import pytest
from django.db import DatabaseError, connection, transaction
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext

from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.audit.models import AuditLog
from crowdraise.files import services as files
from crowdraise.marketplace import schema_subset, services
from crowdraise.marketplace.models import AgentListing, AgentListingVersion, HostedAgentDefinition
from crowdraise.marketplace.tests.support import (
    HOSTED,
    INPUTS,
    PROMPT,
    URL,
    client_for,
    document,
    error,
    hosted_body,
    make_user,
    portable_body,
    publish,
    set_status,
)
from crowdraise.platform.errors import DomainError

pytestmark = pytest.mark.django_db


@pytest.fixture
def seller() -> User:
    return make_user()


@pytest.fixture
def api(seller: User) -> Any:
    return client_for(seller)


def create(api: Any, body: dict[str, Any] | None = None) -> dict[str, Any]:
    response = api.post(URL, body or hosted_body(), format="json")
    assert response.status_code == 201, response.content
    result: dict[str, Any] = response.json()
    return result


def patch(api: Any, listing: dict[str, Any], **changes: Any) -> Any:
    return api.patch(f"{URL}/{listing['id']}", {"version": listing["version"], **changes}, format="json")


def with_property(spec: Any) -> dict[str, Any]:
    return {"type": "object", "properties": {"field": spec}}


# --- MKT-T01, T02 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("delivery", ["hosted", "portable"])
def test_mkt_t01_create_edit_submit(api: Any, seller: User, delivery: str) -> None:
    body = hosted_body() if delivery == "hosted" else portable_body(document(seller))
    listing = create(api, body)
    assert (listing["status"], listing["published_version"]) == ("draft", None)
    edited = patch(api, listing, title="A better title")
    assert edited.status_code == 200, edited.content
    assert (edited.json()["title"], edited.json()["description"]) == ("A better title", body["description"])

    submitted = api.post(f"{URL}/{listing['id']}/submit")
    assert (submitted.status_code, submitted.json()["status"]) == (200, "pending_review")
    detail = api.get(f"{URL}/{listing['id']}").json()
    assert detail == submitted.json()
    if delivery == "hosted":
        assert (detail["hosted"], detail["package"]) == (HOSTED, None)
    else:
        assert detail["hosted"] is None
        assert (detail["package"]["sha256"], detail["package"]["scan_status"]) == ("ab" * 32, "clean")
    actions = AuditLog.objects.filter(target_id=listing["id"]).order_by("seq").values_list("action", flat=True)
    assert list(actions) == ["marketplace.listing_created", "marketplace.listing_submitted"]


def test_mkt_t01_submit_names_everything_missing(api: Any) -> None:
    draft = create(api, {"title": "Only a title", "category": "other", "delivery": "portable"})
    fields = error(api.post(f"{URL}/{draft['id']}/submit"), 400, "validation_error")["fields"]
    assert set(fields) == {"description", "inputs_schema", "outputs_schema", "package_document"}
    draft = create(api, {"title": "Only a title", "category": "other", "delivery": "hosted"})
    assert "hosted" in error(api.post(f"{URL}/{draft['id']}/submit"), 400, "validation_error")["fields"]
    assert api.get(f"{URL}/{draft['id']}").json()["status"] == "draft"


@pytest.mark.parametrize(
    ("role", "status", "code"),
    [
        (Role.FOUNDER, UserStatus.ACTIVE, "forbidden_role"),
        (Role.INVESTOR, UserStatus.ACTIVE, "forbidden_role"),
        (Role.ENGINEER, UserStatus.PENDING_VERIFICATION, "account_not_active"),
    ],
)
def test_mkt_t02_only_active_engineers(role: str, status: str, code: str) -> None:
    api = client_for(make_user(role, status))
    error(api.post(URL, hosted_body(), format="json"), 403, code)
    error(api.get(URL), 403, code)
    assert not AgentListing.objects.exists()


def test_mkt_t02_signed_out() -> None:
    error(client_for(None).get(URL), 401, "unauthenticated")


# --- MKT-T03 ------------------------------------------------------------------------------------------------------


def test_mkt_t03_every_allowed_keyword(api: Any) -> None:
    schema = {
        "type": "object",
        "title": "Inputs",
        "description": "What the agent needs",
        "properties": {
            "text": {
                "type": "string",
                "title": "T",
                "description": "D",
                "default": "ab",
                "minLength": 1,
                "maxLength": 9,
            },
            "count": {"type": "integer", "minimum": 0, "maximum": 5, "default": 3},
            "ratio": {"type": "number", "minimum": 0.5},
            "flag": {"type": "boolean", "default": False},
            "tone": {"enum": ["calm", "bold"], "default": "calm"},
            "size": {"type": "integer", "enum": [1, 2]},
            **{f"extra_{i}": {"type": "string"} for i in range(14)},
        },
        "required": ["text", "tone"],
    }
    assert len(schema["properties"]) == 20
    assert create(api, hosted_body(inputs_schema=schema))["inputs_schema"] == schema


@pytest.mark.parametrize(
    ("schema", "path"),
    [
        (with_property({"type": "object", "properties": {}}), "properties.field.type"),
        (with_property({"type": "array"}), "properties.field.type"),
        (with_property({"type": ["string", "null"]}), "properties.field.type"),
        (with_property({"$ref": "#/x"}), "properties.field"),
        (with_property({"type": "string", "$ref": "#/x"}), "properties.field.$ref"),
        (with_property({"type": "string", "pattern": "a+"}), "properties.field.pattern"),
        (with_property({"type": "string", "minimum": 1}), "properties.field.minimum"),
        (with_property({"type": "string", "minLength": 5, "maxLength": 2}), "properties.field.minLength"),
        (with_property({"type": "string", "minLength": -1}), "properties.field.minLength"),
        (with_property({"type": "integer", "minimum": True}), "properties.field.minimum"),
        (with_property({"type": "integer", "default": "x"}), "properties.field.default"),
        (with_property({"enum": []}), "properties.field.enum"),
        (with_property({"enum": ["a", "a"]}), "properties.field.enum[1]"),
        (with_property({"enum": ["a", None]}), "properties.field.enum[1]"),
        (with_property({"type": "string", "enum": ["a", 1]}), "properties.field.enum[1]"),
        (with_property("string"), "properties.field"),
        ({"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(21)}}, "properties"),
        ({"type": "object", "properties": {}}, "properties"),
        ({"type": "string"}, "type"),
        ({**INPUTS, "$defs": {}}, "$defs"),
        ({**INPUTS, "required": ["other"]}, "required[0]"),
        ({**INPUTS, "required": ["topic", "topic"]}, "required"),
    ],
)
@pytest.mark.parametrize("field", ["inputs_schema", "outputs_schema"])
def test_mkt_t03_refused_with_the_path(api: Any, field: str, schema: dict[str, Any], path: str) -> None:
    fields = error(api.post(URL, hosted_body(**{field: schema}), format="json"), 400, "validation_error")["fields"]
    assert list(fields) == [field]
    assert fields[field][0].startswith(f"{path}: ")


@pytest.mark.parametrize("text", ["\\u0000", "\\ud800"])
def test_mkt_t03_text_postgres_cannot_store_is_a_400(api: Any, text: str) -> None:
    raw = json.dumps(hosted_body(inputs_schema=with_property({"type": "string", "title": "BAD"}))).replace("BAD", text)
    error(api.post(URL, raw, content_type="application/json"), 400, "validation_error")


def test_mkt_t03_schema_limits() -> None:
    schema_subset.validate(with_property({"type": "string", "title": "the text \\u0000 is harmless"}))
    with pytest.raises(schema_subset.SchemaSubsetError, match="bytes"):
        schema_subset.validate(with_property({"type": "string", "title": "x" * schema_subset.MAX_BYTES}))
    with pytest.raises(schema_subset.SchemaSubsetError, match="JSON object"):
        schema_subset.validate([])


# --- MKT-T04, T05 -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("price", "ok"), [(0, True), (499, False), (500, True), (1_000_000, True), (1_000_001, False)])
def test_mkt_t04_prices(api: Any, price: int, ok: bool) -> None:
    response = api.post(URL, hosted_body(price_minor=price), format="json")
    if ok:
        assert (response.status_code, response.json()["price_minor"]) == (201, price)
    else:
        assert list(error(response, 400, "validation_error")["fields"]) == ["price_minor"]


@pytest.mark.parametrize(("fee", "ok"), [(0, True), (9, False), (10, True), (100_000, True), (100_001, False)])
def test_mkt_t04_run_fees(api: Any, fee: int, ok: bool) -> None:
    response = api.post(URL, hosted_body(per_run_fee_minor=fee), format="json")
    assert response.status_code == (201 if ok else 400)
    if not ok:
        assert list(error(response, 400, "validation_error")["fields"]) == ["per_run_fee_minor"]


def test_mkt_t04_portable_has_no_run_fee(api: Any, seller: User) -> None:
    body = portable_body(document(seller), per_run_fee_minor=100)
    assert "per_run_fee_minor" in error(api.post(URL, body, format="json"), 400, "validation_error")["fields"]
    listing = create(api)
    assert "per_run_fee_minor" in error(patch(api, listing, delivery="portable"), 400, "validation_error")["fields"]


def test_mkt_t04_a_higher_minimum_is_checked_again_on_submit(api: Any, settings: Any) -> None:
    listing = create(api, hosted_body(price_minor=500))
    settings.MKT_MIN_PRICE_MINOR = 600
    fields = error(api.post(f"{URL}/{listing['id']}/submit"), 400, "validation_error")["fields"]
    assert list(fields) == ["price_minor"]


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"tools": ["shell"]}, "tools"),
        ({"tools": ["web_search", "web_search"]}, "tools"),
        ({"model": "claude-opus"}, "model"),
        ({"system_prompt": "x" * 8_001}, "system_prompt"),
        ({"system_prompt": "too short"}, "system_prompt"),
        ({"max_tokens_per_run": 8_001}, "max_tokens_per_run"),
        ({"max_tokens_per_run": 255}, "max_tokens_per_run"),
    ],
)
def test_mkt_t05_hosted_limits(api: Any, change: dict[str, Any], field: str) -> None:
    response = api.post(URL, hosted_body(hosted={**HOSTED, **change}), format="json")
    assert list(error(response, 400, "validation_error")["fields"]["hosted"]) == [field]


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"title": "four"}, "title"),
        ({"title": "x" * 81}, "title"),
        ({"description": "x" * 5_001}, "description"),
        ({"category": "games"}, "category"),
        ({"currency": "EUR"}, "currency"),
        ({"sample_results": [{"text": "x"}] * 6}, "sample_results"),
        ({"sample_results": [{}]}, "sample_results"),
        ({"status": "published"}, "status"),
    ],
)
def test_mkt_f01_listing_limits(api: Any, change: dict[str, Any], field: str) -> None:
    fields = error(api.post(URL, hosted_body(**change), format="json"), 400, "validation_error")["fields"]
    assert list(fields) == [field]


# --- MKT-T06 ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["infected", "scan_error", "foreign", "wrong_kind", "missing"])
def test_mkt_t06_package_refused(api: Any, seller: User, case: str) -> None:
    package = {
        "infected": lambda: document(seller, scan="infected").pk,
        "scan_error": lambda: document(seller, scan="error").pk,
        "foreign": lambda: document(make_user()).pk,
        "wrong_kind": lambda: document(seller, kind="cv").pk,
        "missing": uuid.uuid4,
    }[case]()
    response = api.post(URL, {**portable_body(document(seller)), "package_document": str(package)}, format="json")
    assert list(error(response, 400, "validation_error")["fields"]) == ["package_document"]
    assert not AgentListing.objects.exists()


def test_mkt_t06_package_still_scanning(api: Any, seller: User) -> None:
    body = portable_body(document(seller, scan="pending"))
    assert error(api.post(URL, body, format="json"), 409, "file_not_ready") == {"scan_status": "pending"}


def test_mkt_t06_package_marked_infected_after_it_was_attached(api: Any, seller: User) -> None:
    package = document(seller)
    listing = create(api, portable_body(package))
    package.scan_status = "infected"
    package.save(update_fields=["scan_status"])
    assert "package_document" in error(api.post(f"{URL}/{listing['id']}/submit"), 400, "validation_error")["fields"]


def test_mkt_t06_sample_images(api: Any, seller: User) -> None:
    image = document(seller, kind="other", mime="image/png")
    listing = create(api, hosted_body(sample_results=[{"image_document": str(image.pk)}]))
    assert listing["sample_results"] == [{"image_document": str(image.pk)}]
    for bad in (document(seller, kind="other", mime="application/pdf"), document(make_user(), "other", "image/png")):
        response = patch(api, listing, sample_results=[{"image_document": str(bad.pk)}])
        assert "sample_results" in error(response, 400, "validation_error")["fields"]


# --- MKT-T07 to T09 -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["pending_review", "suspended"])
def test_mkt_t07_locked(api: Any, status: str) -> None:
    listing = create(api)
    set_status(AgentListing.objects.get(pk=listing["id"]), status)
    assert error(patch(api, listing, title="Another title"), 409, "listing_locked") == {"status": status}
    assert error(api.post(f"{URL}/{listing['id']}/submit"), 409, "invalid_status_transition")["from"] == status
    error(api.delete(f"{URL}/{listing['id']}"), 409, "listing_not_draft")


def test_mkt_t08_editing_a_published_listing(api: Any) -> None:
    listing = create(api)
    live = publish(listing["id"]).published_version
    assert live is not None
    unchanged = api.get(f"{URL}/{listing['id']}").json()
    assert unchanged["has_unpublished_changes"] is False
    error(api.post(f"{URL}/{listing['id']}/submit"), 409, "invalid_status_transition")

    hosted = {**HOSTED, "system_prompt": "A completely different instruction."}
    edited = patch(api, unchanged, title="Second edition", price_minor=9900, hosted=hosted).json()
    assert (edited["status"], edited["has_unpublished_changes"]) == ("published", True)
    submitted = api.post(f"{URL}/{listing['id']}/submit").json()
    assert (submitted["status"], submitted["price_minor"]) == ("pending_review", 9900)
    assert (submitted["published_version"]["version"], submitted["published_version"]["price_minor"]) == (1, 4900)
    row = AgentListing.objects.get(pk=listing["id"])
    stored = AgentListingVersion.objects.get(pk=live.pk)
    assert row.published_version_id == live.pk
    assert (stored.content["title"], stored.content["hosted"]["system_prompt"]) == ("Launch post writer", PROMPT)


def test_mkt_t08_a_new_package_leaves_the_published_one(api: Any, seller: User) -> None:
    first, second = document(seller), document(seller)
    listing = create(api, portable_body(first))
    publish(listing["id"])
    current = api.get(f"{URL}/{listing['id']}").json()
    edited = patch(api, current, package_document=str(second.pk)).json()
    assert (edited["package"]["document"], edited["has_unpublished_changes"]) == (str(second.pk), True)
    assert AgentListingVersion.objects.get(listing_id=listing["id"]).package_document_id == first.pk


def test_mkt_t09_another_engineer_sees_404(api: Any) -> None:
    listing, stranger = create(api), client_for(make_user())
    url = f"{URL}/{listing['id']}"
    responses = [
        stranger.get(url),
        stranger.patch(url, {"nonsense": 1}, format="json"),
        stranger.delete(url),
        stranger.post(f"{url}/submit"),
        stranger.post(f"{url}/unpublish"),
        api.get(f"{URL}/{uuid.uuid4()}"),
        api.get(f"{URL}/not-a-uuid"),
    ]
    for response in responses:
        error(response, 404, "not_found")
    assert stranger.get(URL).json()["results"] == []


def test_mkt_t09_delete(api: Any) -> None:
    draft, published = create(api), create(api)
    assert api.delete(f"{URL}/{draft['id']}").status_code == 204
    error(api.get(f"{URL}/{draft['id']}"), 404, "not_found")
    publish(published["id"])
    error(api.delete(f"{URL}/{published['id']}"), 409, "listing_not_draft")


# --- Rules around the test plan -----------------------------------------------------------------------------------


def test_mkt_f01_unpublish_takes_it_off_sale_through_the_next_review(api: Any) -> None:
    listing = create(api)
    error(api.post(f"{URL}/{listing['id']}/unpublish"), 409, "invalid_status_transition")
    publish(listing["id"])
    off = api.post(f"{URL}/{listing['id']}/unpublish").json()
    assert (off["status"], off["published_version"]) == ("unpublished", None)
    again = api.post(f"{URL}/{listing['id']}/submit").json()
    assert (again["status"], again["published_version"]) == ("pending_review", None)
    assert AgentListingVersion.objects.filter(listing_id=listing["id"]).count() == 1


def test_mkt_f01_rejected_listing_is_edited_and_submitted_again(api: Any) -> None:
    listing = create(api)
    AgentListing.objects.filter(pk=listing["id"]).update(status="rejected", review_reason="Explain the output.")
    assert api.get(f"{URL}/{listing['id']}").json()["review_reason"] == "Explain the output."
    assert patch(api, listing, description="Now explained.").json()["status"] == "rejected"
    again = api.post(f"{URL}/{listing['id']}/submit").json()
    assert (again["status"], again["review_reason"]) == ("pending_review", "")


def test_mkt_f01_changing_delivery_drops_the_other_side(api: Any, seller: User) -> None:
    listing = create(api)
    portable = patch(
        api, listing, delivery="portable", per_run_fee_minor=0, package_document=str(document(seller).pk)
    ).json()
    assert portable["hosted"] is None and portable["package"] is not None
    assert not HostedAgentDefinition.objects.exists()
    assert "hosted" in error(patch(api, portable, hosted=HOSTED), 400, "validation_error")["fields"]
    hosted = patch(api, portable, delivery="hosted", hosted=HOSTED).json()
    assert hosted["hosted"] == HOSTED and hosted["package"] is None


def test_mkt_f01_a_refused_edit_changes_nothing(api: Any) -> None:
    listing = create(api)
    bad = patch(api, listing, title="Changed title", package_document=str(uuid.uuid4()))
    error(bad, 400, "validation_error")
    assert patch(api, listing, title="First change").status_code == 200
    stale = error(patch(api, listing, title="Lost update", hosted={**HOSTED, "tools": []}), 409, "version_conflict")
    assert stale == {"current_version": 2}
    detail = api.get(f"{URL}/{listing['id']}").json()
    assert (detail["title"], detail["hosted"]) == ("First change", HOSTED)


def test_mkt_f01_create_can_be_retried_with_a_key(api: Any) -> None:
    first = api.post(URL, hosted_body(), format="json", HTTP_IDEMPOTENCY_KEY="one")
    second = api.post(URL, hosted_body(), format="json", HTTP_IDEMPOTENCY_KEY="one")
    assert first.json()["id"] == second.json()["id"]
    assert AgentListing.objects.count() == 1


def test_mkt_f01_list_is_paged_in_constant_queries_without_prompts(api: Any) -> None:
    publish(create(api)["id"])
    with CaptureQueriesContext(connection) as one:
        assert len(api.get(URL).json()["results"]) == 1
    for _ in range(4):
        publish(create(api)["id"])
    with CaptureQueriesContext(connection) as many:
        response = api.get(URL)
    assert len(response.json()["results"]) == 5
    assert len(many) == len(one)
    assert PROMPT not in response.content.decode()
    page = api.get(f"{URL}?limit=2").json()
    assert len(page["results"]) == 2 and page["next_cursor"]


def test_mkt_f01_versions_are_immutable(api: Any) -> None:
    listing = publish(create(api)["id"])
    with pytest.raises(DatabaseError, match="immutable"), transaction.atomic():
        AgentListingVersion.objects.filter(listing=listing).update(price_minor=1)
    with pytest.raises(ProtectedError):
        listing.delete()


def test_mkt_f01_only_images_on_sale_are_shared(api: Any, seller: User) -> None:
    buyer = make_user(Role.FOUNDER)
    image, package = document(seller, kind="other", mime="image/png"), document(seller)
    samples = [{"image_document": str(image.pk)}]
    listing = create(api, portable_body(package, sample_results=samples))

    def readable(user: User, pk: Any) -> bool:
        try:
            return bool(files.get_for_user(pk, user).pk == pk)
        except DomainError as exc:
            assert exc.status == 404
            return False

    assert not readable(buyer, image.pk)
    row = publish(listing["id"])
    assert readable(buyer, image.pk)
    assert not readable(buyer, package.pk)
    assert not readable(make_user(Role.FOUNDER, UserStatus.SUSPENDED), image.pk)
    set_status(row, "suspended")
    assert not readable(buyer, image.pk)


def test_mkt_f01_nothing_private_in_logs_or_audit(api: Any, json_logs: list[dict[str, Any]]) -> None:
    listing = create(api)
    patch(api, listing, sample_results=[{"text": "A private sample"}])
    api.post(f"{URL}/{listing['id']}/submit")
    rows = list(AuditLog.objects.filter(target_id=listing["id"]).values_list("data", flat=True))
    written = json.dumps([json_logs, rows], default=str)
    assert listing["id"] in written
    for secret in (PROMPT, "A private sample", "Writes three launch posts"):
        assert secret not in written


def test_mkt_f01_openapi_lists_the_seven_operations(api: Any) -> None:
    schema = api.get("/api/v1/schema?format=json").json()
    operations = {
        operation["operationId"]: operation
        for path, methods in schema["paths"].items()
        if "/marketplace/seller/" in path
        for operation in methods.values()
    }
    names = ("list", "create", "retrieve", "update", "delete", "submit", "unpublish")
    assert set(operations) == {f"marketplace_seller_listing_{name}" for name in names}
    assert {"400", "403", "404", "409"} <= set(operations["marketplace_seller_listing_update"]["responses"])


@pytest.mark.django_db(transaction=True)
def test_mkt_f01_two_submits_at_once_leave_one_submission() -> None:
    seller = make_user()
    listing = create(client_for(seller))
    barrier, outcomes = threading.Barrier(2), []

    def submit() -> None:
        try:
            barrier.wait()
            services.submit_listing(seller, listing["id"])
            outcomes.append("ok")
        except DomainError as exc:
            outcomes.append(exc.code)
        finally:
            connection.close()

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["invalid_status_transition", "ok"]
