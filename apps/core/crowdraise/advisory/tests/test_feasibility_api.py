# mypy: ignore-errors
"""ADVS-F06: the feasibility review (ADVS-T116..T127)."""

import time
import uuid
from datetime import datetime

import pytest
import time_machine
from drf_spectacular.generators import SchemaGenerator

from crowdraise.accounts.models import Role
from crowdraise.advisory.tests.helpers import (
    API,
    SCOPE,
    UserFactory,
    add_artifact,
    client_for,
    feasibility_content,
    founder,
    investor,
    is_error,
)
from crowdraise.audit.models import AuditLog
from crowdraise.files.models import Document
from crowdraise.matching.tests.factories import make_startup
from crowdraise.platform import ai_quota
from crowdraise.startups.models import ModerationState

pytestmark = pytest.mark.django_db


def get(startup, user=None):
    return client_for(user or investor()).get(f"{API}/startups/{startup.pk}/feasibility")


def document(owner, scan="clean"):
    return Document.objects.create(
        owner=owner,
        kind="pitch_artifact",
        filename="report.pdf",
        s3_key=f"documents/{uuid.uuid4()}",
        declared_mime="application/pdf",
        mime="application/pdf",
        size=10,
        upload_status="uploaded",
        scan_status=scan,
    )


def ready(**fields):
    startup = make_startup(**fields.pop("startup", {}))
    content = fields.pop("content", None) or feasibility_content()
    return startup, add_artifact(startup, content=content, **fields)


def test_advs_t116_the_three_named_sections():
    content = feasibility_content()
    startup, _ = ready(content=content)
    sections = get(startup).json()["sections"]
    assert sections["financial"] == {**content["business_model"], **content["financials"]}
    assert set(sections["financial"]) == {
        "unit_economics",
        "revenue_streams",
        "use_of_funds",
        "projection",
        "assumptions",
        "break_even_month",
    }
    assert sections["legal_regulatory"] == content["legal"]
    assert sections["operational"] == content["operations"]
    assert set(sections["operational"]) == {"team_gaps", "milestones"}


def test_advs_t117_nothing_else_is_lost():
    content = {**feasibility_content(), "exit_options": {"notes": ["Trade sale"]}}
    startup, _ = ready(content=content)
    sections = get(startup).json()["sections"]
    moved = {"business_model", "financials", "legal", "operations", "computed", "facts", "assumptions_and_gaps"}
    for key in set(content) - moved:
        assert sections[key] == content[key], key
    assert set(sections) == set(content) - moved | {"financial", "legal_regulatory", "operational"}


def test_advs_t118_internal_scores_stay_internal():
    content = {**feasibility_content(), "quality": {"grounding": 4}}
    startup, _ = ready(content=content, quality={"status": "passed", "attempts": 1, "scores": {"grounding": 4}})
    response = get(startup)
    body = response.json()
    assert (body["score"], body["verdict"]) == (65, "promising")
    for word in ("computed", "quality", "grounding", "attempts"):
        assert f'"{word}"' not in response.content.decode()


def test_advs_t119_information_only():
    startup, _ = ready()
    body = get(startup).json()
    assert body["verdict_note"] == (
        "The score and verdict describe the founder's plan. They are not a recommendation to invest."
    )
    assert (body["advisory_scope"], body["ai_generated"]) == (SCOPE, True)
    assert (body["ai_model"], body["ai_prompt_version"]) == ("model-1", "artifact_feasibility@v1")


def test_advs_t120_facts_are_copied():
    content = feasibility_content()
    startup, _ = ready(content=content)
    body = get(startup).json()
    assert body["facts"] == content["facts"]
    assert (body["facts"]["funding_ask_minor"], body["facts"]["currency"]) == (75_000_000, "USD")
    assert body["facts"]["equity_pct"] == "10.00"
    assert body["assumptions_and_gaps"] == content["assumptions_and_gaps"]


def test_advs_t121_a_fresh_download_url_every_time():
    startup, artifact = ready()
    artifact.file = document(startup.owner)
    artifact.save()
    user, seen = investor(), []
    for second in (0, 2):
        with time_machine.travel(datetime.fromisoformat(f"2027-01-05T10:00:0{second}+00:00"), tick=False):
            body = get(startup, user).json()
        expires = datetime.fromisoformat(body["download_expires_at"])
        assert (expires - datetime.fromisoformat(f"2027-01-05T10:00:0{second}+00:00")).total_seconds() <= 300
        seen.append(body["download_url"])
    assert seen[0] != seen[1] and all(url.startswith("http") for url in seen)


@pytest.mark.parametrize("scan", [None, "pending", "infected"])
def test_advs_t121_without_a_clean_file(scan):
    startup, artifact = ready()
    if scan:
        artifact.file = document(startup.owner, scan)
        artifact.save()
    response = get(startup)
    assert response.status_code == 200
    assert (response.json()["download_url"], response.json()["download_expires_at"]) == (None, None)


def test_advs_t122_no_ready_report():
    startup = make_startup()
    is_error(get(startup), 404, "feasibility_not_found")
    add_artifact(startup, status="generating")
    add_artifact(startup, version=2, status="failed")
    add_artifact(startup, "deck")
    is_error(get(startup), 404, "feasibility_not_found")


def test_advs_t123_visibility():
    owner, admin = founder(), UserFactory(role=Role.ADMIN)
    published, _ = ready(startup={"owner": owner})
    for user in (investor(), founder(), owner, admin):
        assert get(published, user).status_code == 200
    is_error(client_for().get(f"{API}/startups/{published.pk}/feasibility"), 401, "unauthenticated")
    for fields in (
        {"status": "draft"},
        {"moderation_state": ModerationState.HIDDEN},
        {"moderation_state": ModerationState.REMOVED},
    ):
        startup, _ = ready(startup={"owner": owner, **fields})
        is_error(get(startup), 404, "not_found")
        assert get(startup, owner).status_code == 200
        assert get(startup, admin).status_code == 200


def test_advs_t124_the_newest_ready_version():
    startup, _ = ready()
    newer = {**feasibility_content(), "computed": {"score": 80, "verdict": "strong"}}
    add_artifact(startup, version=2, context_version=5, content=newer)
    add_artifact(startup, version=3, status="generating")
    body = get(startup).json()
    assert (body["version"], body["context_version"], body["score"]) == (2, 5, 80)


def test_advs_t125_no_ai_use(fake_ai):
    startup, _ = ready()
    user, before = investor(), AuditLog.objects.count()
    assert get(startup, user).status_code == 200
    assert fake_ai.calls == [] and ai_quota.usage(user.pk)["used"] == 0
    assert AuditLog.objects.count() == before


def test_advs_t126_headers_and_openapi():
    startup, _ = ready()
    assert get(startup)["Cache-Control"] == "private, no-store"
    paths = SchemaGenerator().get_schema(request=None, public=True)["paths"]
    operation = next(ops["get"] for path, ops in paths.items() if path.endswith("/feasibility"))
    assert operation["operationId"] == "startups_feasibility"
    text = str(operation["responses"])
    for code in ("not_found", "feasibility_not_found"):
        assert f"'code': '{code}'" in text
    assert "verdict_note" in str(operation["responses"]["200"])


def test_advs_t127_performance(django_assert_max_num_queries):
    startup, artifact = ready()
    artifact.file = document(startup.owner)
    artifact.save()
    client, url = client_for(investor()), f"{API}/startups/{startup.pk}/feasibility"
    client.get(url)
    with django_assert_max_num_queries(6):
        client.get(url)
    times = []
    for _ in range(50):
        started = time.perf_counter()
        assert client.get(url).status_code == 200
        times.append(time.perf_counter() - started)
    assert sorted(times)[47] < 0.150
