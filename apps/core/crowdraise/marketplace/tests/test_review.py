"""MKT-F02 Admin review: MKT-T10 to T14 of docs/17-mkt/tests/README.md, plus the rules around them."""

import json
import threading
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from crowdraise.accounts.models import Role, User
from crowdraise.audit.models import AuditLog
from crowdraise.events.models import OutboxEvent
from crowdraise.files import services as files
from crowdraise.marketplace import review, services
from crowdraise.marketplace.models import AgentListing, AgentListingVersion
from crowdraise.marketplace.tests.support import (
    ADMIN_URL,
    HOSTED,
    PROMPT,
    URL,
    client_for,
    decide,
    document,
    error,
    hosted_body,
    make_user,
    portable_body,
    reviewer,
    reviewer_client,
)
from crowdraise.platform.errors import DomainError

pytestmark = pytest.mark.django_db

REASON = "The samples do not match the description."


@pytest.fixture
def seller() -> User:
    return make_user()


@pytest.fixture
def api(seller: User) -> Any:
    return client_for(seller)


@pytest.fixture
def admin() -> User:
    return reviewer()


@pytest.fixture
def desk(admin: User) -> Any:
    return reviewer_client(admin)


def submitted(api: Any, body: dict[str, Any] | None = None) -> str:
    response = api.post(URL, body or hosted_body(), format="json")
    assert response.status_code == 201, response.content
    pk = str(response.json()["id"])
    assert api.post(f"{URL}/{pk}/submit").status_code == 200
    return pk


def edit_and_submit(api: Any, pk: str, **changes: Any) -> None:
    version = api.get(f"{URL}/{pk}").json()["version"]
    assert api.patch(f"{URL}/{pk}", {"version": version, **changes}, format="json").status_code == 200
    assert api.post(f"{URL}/{pk}/submit").status_code == 200


def ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.content
    result: dict[str, Any] = response.json()
    return result


def notifications(pk: str) -> list[dict[str, Any]]:
    rows = OutboxEvent.objects.filter(type="notification.requested", payload__payload__listing_id=pk)
    return [row.payload for row in rows.order_by("created_at")]


def test_mkt_t10_approve(api: Any, desk: Any, admin: User, seller: User) -> None:
    pk = submitted(api)
    body = ok(decide(desk, pk, "approve"))
    assert (body["status"], body["published_version"]["version"]) == ("published", 1)
    version = AgentListingVersion.objects.get(listing__pk=pk)
    assert (version.price_minor, version.content["hosted"]) == (4900, HOSTED)
    mine = api.get(f"{URL}/{pk}").json()
    assert (mine["status"], mine["has_unpublished_changes"]) == ("published", False)

    row = AuditLog.objects.get(target_id=pk, action="marketplace.listing_approve")
    assert (row.actor_id, row.data["before"], row.data["after"]) == (
        admin.pk,
        {"status": "pending_review"},
        {"status": "published"},
    )
    event = OutboxEvent.objects.get(type="marketplace.listing_decision")
    assert event.payload == {"listing_id": pk, "decision": "approve", "version": 1}
    (note,) = notifications(pk)
    assert (note["user_id"], note["event_type"]) == (str(seller.pk), "marketplace.listing_decision")
    assert note["body"] == 'Your listing "Launch post writer" was approved and is on sale.'


def test_mkt_t10_a_second_approval_leaves_version_one_unchanged(api: Any, desk: Any) -> None:
    pk = submitted(api)
    ok(decide(desk, pk, "approve"))
    before = AgentListingVersion.objects.filter(listing__pk=pk).values().get()
    edit_and_submit(api, pk, title="Second edition", price_minor=9900)
    assert ok(decide(desk, pk, "approve"))["published_version"]["version"] == 2
    assert AgentListingVersion.objects.filter(pk=before["id"]).values().get() == before
    second = AgentListingVersion.objects.get(listing__pk=pk, version=2)
    assert (second.content["title"], second.price_minor) == ("Second edition", 9900)


def test_mkt_t10_the_number_continues_after_unpublishing(api: Any, desk: Any) -> None:
    pk = submitted(api)
    ok(decide(desk, pk, "approve"))
    ok(api.post(f"{URL}/{pk}/unpublish"))
    ok(api.post(f"{URL}/{pk}/submit"))
    assert ok(decide(desk, pk, "approve"))["published_version"]["version"] == 2


def test_mkt_t10_portable_version_keeps_its_package(api: Any, desk: Any, seller: User) -> None:
    package = document(seller)
    pk = submitted(api, portable_body(package))
    ok(decide(desk, pk, "approve"))
    version = AgentListingVersion.objects.get(listing__pk=pk)
    assert (version.package_document_id, version.sha256) == (package.pk, package.sha256)


def test_mkt_t11_reject_an_edit(api: Any, desk: Any) -> None:
    pk = submitted(api)
    ok(decide(desk, pk, "approve"))
    edit_and_submit(api, pk, title="Second edition", price_minor=9900)
    ok(decide(desk, pk, "reject", REASON))
    mine = api.get(f"{URL}/{pk}").json()
    assert (mine["status"], mine["review_reason"], mine["title"]) == ("rejected", REASON, "Second edition")
    assert (mine["published_version"]["version"], mine["published_version"]["price_minor"]) == (1, 4900)
    body = notifications(pk)[-1]["body"]
    assert "stays on sale" in body and REASON not in body
    assert AuditLog.objects.get(target_id=pk, action="marketplace.listing_reject").data["reason"] == REASON

    ok(api.post(f"{URL}/{pk}/submit"))
    assert ok(decide(desk, pk, "approve"))["review_reason"] == ""


def test_mkt_t11_reject_the_first_submission(api: Any, desk: Any) -> None:
    pk = submitted(api)
    assert ok(decide(desk, pk, "reject", REASON))["published_version"] is None
    assert "stays on sale" not in notifications(pk)[-1]["body"]
    assert not AgentListingVersion.objects.exists()


def test_mkt_t12_suspend_and_reinstate(api: Any, desk: Any, seller: User) -> None:
    image = document(seller, kind="other", mime="image/png")
    pk = submitted(api, hosted_body(sample_results=[{"image_document": str(image.pk)}]))
    ok(decide(desk, pk, "approve"))
    buyer = make_user(Role.FOUNDER)
    assert files.get_for_user(image.pk, buyer)

    assert ok(decide(desk, pk, "suspend", REASON))["status"] == "suspended"
    assert api.get(f"{URL}/{pk}").json()["review_reason"] == REASON
    with pytest.raises(DomainError):
        files.get_for_user(image.pk, buyer)
    back = ok(decide(desk, pk, "reinstate"))
    assert (back["status"], back["review_reason"], back["published_version"]["version"]) == ("published", "", 1)
    assert files.get_for_user(image.pk, buyer)
    assert AgentListingVersion.objects.filter(listing__pk=pk).count() == 1


@pytest.mark.parametrize("decision", ["reject", "suspend"])
@pytest.mark.parametrize("reason", ["", "too short", " " * 30, "x" * 2_001])
def test_mkt_t13_reason_needed(api: Any, desk: Any, decision: str, reason: str) -> None:
    pk = submitted(api)
    if decision == "suspend":
        ok(decide(desk, pk, "approve"))
    before = AgentListing.objects.get(pk=pk).status
    assert list(error(decide(desk, pk, decision, reason), 400, "validation_error")["fields"]) == ["reason"]
    assert AgentListing.objects.get(pk=pk).status == before


def test_mkt_t13_an_email_in_the_reason_is_a_400(api: Any, desk: Any) -> None:
    pk = submitted(api)
    for decision in ("approve", "reject"):
        response = decide(desk, pk, decision, "Please write to someone@example.com first.")
        assert "reason" in error(response, 400, "validation_error")["fields"]


def test_mkt_t13_wrong_status(api: Any, desk: Any) -> None:
    allowed = {
        "pending_review": {"approve", "reject"},
        "published": {"suspend"},
        "suspended": {"reinstate"},
        "rejected": set(),
        "unpublished": set(),
    }
    pk = submitted(api)
    for status, fine in allowed.items():
        AgentListing.objects.filter(pk=pk).update(status=status)
        for decision in set(review.DECISIONS) - fine:
            details = error(decide(desk, pk, decision, REASON), 409, "invalid_status_transition")
            assert details["from"] == status
    assert not OutboxEvent.objects.filter(type="marketplace.listing_decision").exists()
    assert "decision" in error(decide(desk, pk, "publish"), 400, "validation_error")["fields"]


def test_mkt_t13_same_key_twice_is_one_decision(api: Any, desk: Any) -> None:
    pk = submitted(api)
    first, second = (decide(desk, pk, "approve", key="same") for _ in range(2))
    assert ok(first) == ok(second)
    assert AgentListingVersion.objects.count() == 1
    assert AuditLog.objects.filter(action="marketplace.listing_approve").count() == 1
    response = desk.post(f"{ADMIN_URL}/{pk}/decision", {"decision": "approve"}, format="json")
    error(response, 400, "idempotency_key_required")


def test_mkt_t14_who_may_review(api: Any, seller: User) -> None:
    pk = submitted(api)
    urls = (ADMIN_URL, f"{ADMIN_URL}/{pk}")
    other_area = reviewer_client(reviewer("kyc"))
    for client, status, code in (
        (other_area, 403, "forbidden_role"),
        (api, 403, "forbidden_role"),
        (client_for(None), 401, "unauthenticated"),
    ):
        for url in urls:
            error(client.get(url), status, code)
        error(decide(client, pk, "approve"), status, code)
    without_mfa = client_for(reviewer())
    assert without_mfa.get(ADMIN_URL).status_code == 403
    assert AgentListing.objects.get(pk=pk).status == "pending_review"


# --- Rules around the test plan -----------------------------------------------------------------------------------


def test_mkt_f02_approval_checks_the_files_and_the_seller_again(api: Any, desk: Any, seller: User) -> None:
    package = document(seller)
    pk = submitted(api, portable_body(package))
    package.scan_status = "infected"
    package.save(update_fields=["scan_status"])
    assert ok(desk.get(f"{ADMIN_URL}/{pk}"))["package"]["scan_status"] == "infected"
    error(decide(desk, pk, "approve"), 409, "file_not_available")
    package.scan_status = "clean"
    package.save(update_fields=["scan_status"])
    User.objects.filter(pk=seller.pk).update(status="suspended")
    error(decide(desk, pk, "approve"), 409, "seller_not_active")
    assert not AgentListingVersion.objects.exists()
    assert ok(decide(desk, pk, "reject", REASON))["status"] == "rejected"


def test_mkt_f02_a_listing_changed_since_it_was_read_is_not_approved(api: Any, desk: Any) -> None:
    pk = submitted(api)
    seen = ok(desk.get(f"{ADMIN_URL}/{pk}"))["version"]
    ok(decide(desk, pk, "reject", REASON))
    edit_and_submit(api, pk, title="Something else entirely")
    details = error(decide(desk, pk, "approve", version=seen), 409, "version_conflict")
    assert ok(decide(desk, pk, "approve", version=details["current_version"]))["status"] == "published"


def test_mkt_f02_queue_is_oldest_submission_first(api: Any, desk: Any) -> None:
    first, second, third = (submitted(api) for _ in range(3))
    ok(decide(desk, first, "reject", REASON))
    ok(api.post(f"{URL}/{first}/submit"))  # created first, but submitted last
    api.post(URL, hosted_body(), format="json")  # a draft is not listed
    page = ok(desk.get(f"{ADMIN_URL}?limit=2"))
    rest = ok(desk.get(f"{ADMIN_URL}?limit=2&cursor={page['next_cursor']}"))
    assert [row["id"] for row in page["results"] + rest["results"]] == [second, third, first]
    assert rest["next_cursor"] is None

    ok(decide(desk, second, "approve"))
    assert [row["id"] for row in ok(desk.get(f"{ADMIN_URL}?status=published"))["results"]] == [second]
    for bad in ("draft", "nonsense"):
        assert "status" in error(desk.get(f"{ADMIN_URL}?status={bad}"), 400, "validation_error")["fields"]


def test_mkt_f02_queue_runs_in_constant_queries(api: Any, desk: Any) -> None:
    submitted(api)
    with CaptureQueriesContext(connection) as one:
        ok(desk.get(ADMIN_URL))
    for _ in range(3):
        submitted(client_for(make_user()))
    with CaptureQueriesContext(connection) as many:
        assert len(ok(desk.get(ADMIN_URL))["results"]) == 4
    assert len(many) == len(one)


def test_mkt_f02_detail_shows_both_versions(api: Any, desk: Any, seller: User) -> None:
    pk = submitted(api)
    ok(decide(desk, pk, "approve"))
    prompt = "A completely different instruction."
    edit_and_submit(api, pk, title="Second edition", hosted={**HOSTED, "system_prompt": prompt})
    detail = ok(desk.get(f"{ADMIN_URL}/{pk}"))
    live = detail["published_version"]
    assert (detail["title"], detail["hosted"]["system_prompt"]) == ("Second edition", prompt)
    assert (live["content"]["title"], live["content"]["hosted"]["system_prompt"]) == ("Launch post writer", PROMPT)
    assert detail["seller"] == {"id": str(seller.pk), "full_name": seller.full_name, "status": "active"}
    assert "content" not in api.get(f"{URL}/{pk}").json()["published_version"]


def test_mkt_f02_drafts_stay_private(api: Any, desk: Any) -> None:
    draft = api.post(URL, hosted_body(), format="json").json()["id"]
    for pk in (draft, uuid.uuid4(), "nonsense"):
        error(desk.get(f"{ADMIN_URL}/{pk}"), 404, "not_found")
        error(decide(desk, pk, "approve"), 404, "not_found")


def test_mkt_f02_reviewers_see_the_sample_images(api: Any, seller: User, admin: User) -> None:
    image = document(seller, kind="other", mime="image/png")
    draft = api.post(URL, hosted_body(sample_results=[{"image_document": str(image.pk)}]), format="json").json()["id"]
    with pytest.raises(DomainError):
        files.get_for_user(image.pk, admin)
    ok(api.post(f"{URL}/{draft}/submit"))
    assert files.get_for_user(image.pk, admin)
    for outsider in (reviewer("kyc"), make_user(Role.FOUNDER)):
        with pytest.raises(DomainError):
            files.get_for_user(image.pk, outsider)


def test_mkt_f02_a_title_like_an_email_does_not_block_a_decision(api: Any, desk: Any) -> None:
    pk = submitted(api, hosted_body(title="Write to me@example.com"))
    ok(decide(desk, pk, "approve"))
    assert notifications(pk)[-1]["body"] == "Your listing was approved and is on sale."


def test_mkt_f02_counts(api: Any, desk: Any) -> None:
    assert review.counts() == {"pending_review": 0, "suspended": 0}
    first, _, _ = (submitted(api) for _ in range(3))
    ok(decide(desk, first, "approve"))
    ok(decide(desk, first, "suspend", REASON))
    assert review.counts() == {"pending_review": 2, "suspended": 1}


def test_mkt_f02_decision_and_audit_commit_together(api: Any, admin: User, monkeypatch: pytest.MonkeyPatch) -> None:
    pk = submitted(api)

    def broken(**_: Any) -> None:
        raise RuntimeError("audit is down")

    monkeypatch.setattr("crowdraise.audit.services.record", broken)
    with pytest.raises(RuntimeError):
        review.decide(AgentListing.objects.get(pk=pk), "approve", actor=admin)
    assert AgentListing.objects.get(pk=pk).status == "pending_review"
    assert not AgentListingVersion.objects.exists()
    assert not OutboxEvent.objects.filter(type="marketplace.listing_decision").exists()


def test_mkt_f02_no_prompt_or_reason_in_logs(api: Any, desk: Any, json_logs: list[dict[str, Any]]) -> None:
    pk = submitted(api)
    ok(decide(desk, pk, "reject", REASON))
    written = json.dumps(json_logs, default=str)
    assert pk in written and REASON not in written and PROMPT not in written


def test_mkt_f02_openapi(api: Any) -> None:
    schema = api.get("/api/v1/schema?format=json").json()
    operations = {
        operation["operationId"]: operation["responses"]
        for path, methods in schema["paths"].items()
        if "/admin/marketplace/" in path
        for operation in methods.values()
    }
    assert set(operations) == {
        "admin_marketplace_listings",
        "admin_marketplace_listing_detail",
        "admin_marketplace_listing_decision",
    }
    assert {"200", "400", "403", "404", "409"} <= set(operations["admin_marketplace_listing_decision"])


@pytest.mark.django_db(transaction=True)
def test_mkt_f02_two_admins_at_once_make_one_decision() -> None:
    seller = make_user()
    pk = submitted(client_for(seller))
    admins, listing = [reviewer(), reviewer()], AgentListing.objects.get(pk=pk)
    barrier, outcomes = threading.Barrier(2), []

    def run(decision: str, actor: User) -> None:
        try:
            barrier.wait()
            review.decide(listing, decision, actor=actor, reason=REASON)
            outcomes.append("ok")
        except DomainError as exc:
            outcomes.append(exc.code)
        finally:
            connection.close()

    pairs = zip(("approve", "reject"), admins, strict=True)
    threads = [threading.Thread(target=run, args=pair) for pair in pairs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes) == ["invalid_status_transition", "ok"]
    assert services.seller_listings(seller).get().status in ("published", "rejected")
