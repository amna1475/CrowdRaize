"""Helpers shared by the MKT tests (tests/README.md section 1); each feature adds what it needs."""

import copy
import uuid
from typing import Any

from rest_framework.test import APIClient

from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.auth.tests.factories import AdminFactory, force_mfa
from crowdraise.files.models import Document
from crowdraise.marketplace import review, services
from crowdraise.marketplace.models import AgentListing

URL = "/api/v1/marketplace/seller/listings"
ADMIN_URL = "/api/v1/admin/marketplace/listings"
PROMPT = "You write short, factual launch posts for startups."
INPUTS = {"type": "object", "properties": {"topic": {"type": "string", "maxLength": 200}}, "required": ["topic"]}
OUTPUTS = {"type": "object", "properties": {"post": {"type": "string"}}, "required": ["post"]}
HOSTED = {"system_prompt": PROMPT, "tools": ["web_search"], "model": "standard", "max_tokens_per_run": 2000}


def make_user(role: str = Role.ENGINEER, status: str = UserStatus.ACTIVE) -> User:
    return User.objects.create_user(f"{uuid.uuid4().hex}@example.com", role=role, status=status)


def client_for(user: User | None) -> Any:
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


def document(owner: User, kind: str = "agent_package", mime: str = "application/zip", scan: str = "clean") -> Document:
    pk = uuid.uuid4()
    return Document.objects.create(
        id=pk,
        owner=owner,
        kind=kind,
        filename="agent.zip",
        s3_key=f"documents/{kind}/{owner.pk}/{pk}",
        declared_mime=mime,
        mime=mime,
        size=1200,
        sha256="ab" * 32,
        upload_status="uploaded",
        scan_status=scan,
    )


def hosted_body(**changes: Any) -> dict[str, Any]:
    body = {
        "title": "Launch post writer",
        "category": "social_media",
        "delivery": "hosted",
        "description": "Writes three launch posts from one topic.",
        "inputs_schema": INPUTS,
        "outputs_schema": OUTPUTS,
        "sample_results": [{"text": "Today we are opening the doors."}],
        "price_minor": 4900,
        "per_run_fee_minor": 100,
        "hosted": HOSTED,
    }
    return copy.deepcopy({**body, **changes})


def portable_body(package: Document, **changes: Any) -> dict[str, Any]:
    body = hosted_body(delivery="portable", per_run_fee_minor=0, package_document=str(package.pk))
    del body["hosted"]
    return {**body, **changes}


def error(response: Any, status: int, code: str) -> dict[str, Any]:
    body = response.json()
    assert (response.status_code, body["error"]["code"]) == (status, code), body
    details: dict[str, Any] = body["error"]["details"]
    return details


def set_status(listing: AgentListing, status: str) -> None:
    AgentListing.objects.filter(pk=listing.pk).update(status=status)


def reviewer(*areas: str) -> User:
    user: User = AdminFactory(permissions=list(areas or ("marketplace",)))
    return user


def reviewer_client(user: User | None = None) -> Any:
    client = APIClient()
    force_mfa(client, user or reviewer())
    return client


def decide(client: Any, listing_id: Any, decision: str, reason: str = "", key: str = "", **extra: Any) -> Any:
    return client.post(
        f"{ADMIN_URL}/{listing_id}/decision",
        {"decision": decision, "reason": reason, **extra},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key or uuid.uuid4().hex,
    )


def publish(listing_id: Any) -> AgentListing:
    """Submit and approve, through the real services."""
    listing = AgentListing.objects.select_related("seller").get(pk=listing_id)
    services.submit_listing(listing.seller, listing_id)
    return review.decide(listing, review.APPROVE, actor=reviewer())
