# mypy: ignore-errors
"""Shared setup for the ASST tests (docs/16-asst/tests/README.md §1)."""

import uuid
from datetime import timedelta
from typing import Any
from uuid import UUID

from django.utils import timezone
from rest_framework.test import APIClient

from crowdraise.accounts.models import Role
from crowdraise.auth.tests.factories import UserFactory
from crowdraise.contracts.models import Contract
from crowdraise.deals.models import Deal, DealStatus
from crowdraise.integrations import sanitize
from crowdraise.integrations.mcp import default_snapshot
from crowdraise.integrations.models import Integration, ProgressSnapshot
from crowdraise.milestones.models import Milestone
from crowdraise.platform import providers, service_jwt
from crowdraise.startups.models import Startup

TOOLS = "/internal/assistant/tools"


def make_startup(name: str) -> Startup:
    founder = UserFactory(role=Role.FOUNDER)
    return Startup.objects.create(
        owner=founder, name=name, slug=f"s-{uuid.uuid4().hex[:10]}", industry="saas", stage="seed"
    )


def make_deal(investor: Any, startup: Startup, status: str = DealStatus.OPEN) -> Deal:
    return Deal.objects.create(startup=startup, founder=startup.owner, investor=investor, status=status)


def make_contract(investor: Any, startup: Startup, status: str = "ACTIVE", amount: int = 10_000_000) -> Contract:
    deal = make_deal(investor, startup, DealStatus.CONTRACTED)
    contract = Contract.objects.create(
        deal=deal,
        summary_version=1,
        title="t",
        terms_snapshot={"investment_amount": amount},
        currency="USD",
        funding_mode="lump_sum",
        status=status,
        founder=startup.owner,
        investor=investor,
        startup=startup,
    )
    Milestone.objects.create(
        contract=contract,
        seq=1,
        title="Launch",
        release_amount_minor=amount,
        currency="USD",
        due_at=timezone.now() - timedelta(days=1),
    )
    return contract


def connect(startup: Startup, provider: str = "jira", status: str = "connected") -> Integration:
    return Integration.objects.create(
        startup=startup,
        founder=startup.owner,
        provider=provider,
        status=status,
        resources=[{"id": "p1", "name": "P", "type": "project"}],
        enc_access_token="token",
        enc_refresh_token="refresh",
        token_expires_at=timezone.now() + timedelta(days=1),
    )


def snapshot(startup: Startup, provider: str = "jira", age_minutes: int = 1, **changes: Any) -> ProgressSnapshot:
    row = Integration.objects.filter(startup=startup, provider=provider).first() or connect(startup, provider)
    body = {**default_snapshot(provider), **changes}
    items, metrics = sanitize.split(body)
    return ProgressSnapshot.objects.create(
        startup=startup,
        integration=row,
        provider=provider,
        items=items,
        metrics=metrics,
        fetched_at=timezone.now() - timedelta(minutes=age_minutes),
        trigger="scheduled",
        content_hash=sanitize.content_hash(items, metrics),
    )


def mcp(provider: str = "jira") -> Any:
    return providers.get(f"mcp_{provider}").__wrapped__


def portfolio() -> dict[str, Any]:
    """An investor with A (contract, Jira and Notion), B (contract, no Jira), C (deal only); X is someone else's."""
    investor = UserFactory(role=Role.INVESTOR)
    a, b, c, x = (make_startup(n) for n in ("Acme", "Borealis", "Cinder", "Xenon"))
    make_contract(investor, a)
    make_contract(investor, b)
    make_deal(investor, c)
    make_contract(UserFactory(role=Role.INVESTOR), x)
    for startup in (a, c, x):
        snapshot(startup, "jira")
    snapshot(a, "notion")
    return {"investor": investor, "a": a, "b": b, "c": c, "x": x}


def service_client(sub: UUID | str, iss: str = "ai", rid: str = "") -> APIClient:
    client = APIClient()
    token = service_jwt.mint(iss, "core", str(sub), rid or uuid.uuid4().hex, None, 60)
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def tool(name: str, investor: Any, startup: Any, *, rid: str = "", **args: Any) -> Any:
    query = {"investor_id": str(investor.pk), "startup_id": str(getattr(startup, "pk", startup)), **args}
    return service_client(investor.pk, rid=rid).get(f"{TOOLS}/{name}", query)
