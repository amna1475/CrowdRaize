# mypy: ignore-errors
# ruff: noqa: S101, E501
"""ONBD-T39 .. T47 (ONBD-F06): identity submission, the zero-retention guard, automatic checks and resubmission."""

import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
import respx
from django.db import connection

from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.audit.models import AuditLog
from crowdraise.files.scanners import EICAR
from crowdraise.onboarding.identity import CheckOutcome, CheckResult, non_ai
from crowdraise.onboarding.identity.runner import run_checks
from crowdraise.onboarding.models import OnboardingState, PersonalDetails, VerificationCase
from crowdraise.onboarding.tests.helpers import API, api, code, details, events_of, jpeg, upload_doc, user_in
from crowdraise.platform.providers import ProviderError, ProviderNotConfigured, ProviderUnavailable

pytestmark = pytest.mark.django_db
VERIFY = f"{API}/verification"
CHECKS = ("doc_type", "legibility", "name_match", "dob_match", "face_match")


@pytest.fixture
def agreement(set_setting):
    set_setting("KYC_AI_ZERO_RETENTION_AGREEMENT", True)


def pending_user(role=Role.FOUNDER, **fields):
    user = user_in(UserStatus.PENDING_VERIFICATION, role, country="US", **fields)
    PersonalDetails.objects.create(user=user, state="CA", date_of_birth="1990-01-15")
    return user


def images(user, **overrides):
    out = {}
    for kind in ("id_front", "id_back", "selfie"):
        data = overrides.get(kind, jpeg())
        out[kind] = str(upload_doc(user, kind, data, "image/jpeg").pk)
    return out


def submit(client, user, **over):
    body = {"id_document_type": "drivers_licence", **images(user), **over}
    return client.post(VERIFY, body, format="json")


def case_of(user):
    return VerificationCase.objects.filter(user=user).order_by("-attempt").first()


def result(score=0.95, **kinds):
    return CheckResult({name: kinds.get(name, CheckOutcome("pass", score)) for name in CHECKS})


def test_onbd_t39_submit_guards(fake_identity) -> None:
    onboarding = user_in(UserStatus.PENDING_ONBOARDING)
    r = api(onboarding).post(VERIFY, {"id_document_type": "state_id"}, format="json")
    assert r.status_code == 409 and code(r) == "onboarding_incomplete" and "basics" in details(r)["missing_steps"]
    active = user_in(UserStatus.ACTIVE)
    r = submit(api(active), active)
    assert r.status_code == 409 and code(r) == "already_verified"
    user = pending_user()
    client = api(user)
    other = upload_doc(user_in(), "selfie", jpeg(), "image/jpeg")
    r = client.post(VERIFY, {**images(user), "id_document_type": "state_id", "selfie": str(other.pk)}, format="json")
    assert r.status_code == 404 and code(r) == "not_found"
    wrong = {**images(user), "id_document_type": "state_id"}
    wrong["id_front"] = wrong["selfie"]
    r = client.post(VERIFY, wrong, format="json")
    assert r.status_code == 400 and code(r) == "validation_error" and "id_front" in details(r)["fields"]
    pending = upload_doc(user, "selfie", jpeg(), "image/jpeg", scan=False)
    r = client.post(VERIFY, {**images(user), "id_document_type": "state_id", "selfie": str(pending.pk)}, format="json")
    assert r.status_code == 400 and code(r) == "document_not_ready" and "selfie" in details(r)["fields"]
    infected = upload_doc(user, "selfie", jpeg() + EICAR, "image/jpeg")
    r = client.post(VERIFY, {**images(user), "id_document_type": "state_id", "selfie": str(infected.pk)}, format="json")
    assert code(r) == "document_not_ready" and details(r)["scan_status"]["selfie"] == "infected"
    docs = images(user)
    assert client.post(VERIFY, {"id_document_type": "state_id", **docs}, format="json").status_code == 201
    reuser = pending_user()
    r = api(reuser).post(VERIFY, {"id_document_type": "state_id", **docs}, format="json")
    assert r.status_code in (400, 404)  # someone else's file, or one already used: never accepted
    mine = images(reuser)
    first = submit(api(reuser), reuser, **mine)
    assert first.status_code == 201
    VerificationCase.objects.filter(user=reuser).update(status="rejected")  # closed, so a new case may start
    User.objects.filter(pk=reuser.pk).update(status=UserStatus.REJECTED)
    r = api(reuser).post(VERIFY, {"id_document_type": "state_id", **mine}, format="json")
    assert r.status_code == 400 and "already used" in json.dumps(details(r)["fields"])


def test_onbd_t40_successful_submit_and_auto_pass(fake_identity, agreement, django_capture_on_commit_callbacks) -> None:
    user = pending_user()
    client = api(user)
    from unittest import mock

    from crowdraise.onboarding import tasks as onboarding_tasks

    def inline(case_id):
        onboarding_tasks.run_identity_checks.apply(args=(case_id,))

    with (
        mock.patch.object(onboarding_tasks.run_identity_checks, "delay", side_effect=inline) as scheduled,
        django_capture_on_commit_callbacks(execute=True),
    ):
        r = submit(client, user)
    assert scheduled.call_count == 1  # scheduled once, after the commit
    body = r.json()
    assert r.status_code == 201 and body["status"] == "submitted" and body["attempt"] == 1
    case = VerificationCase.objects.get(user=user)
    assert case.status == "auto_passed" and case.check_mode == "ai_provider"  # the checks ran after commit
    assert set(case.image_hashes) == set(case.documents.values()) and all(
        len(h) == 64 for h in case.image_hashes.values()
    )
    state = OnboardingState.objects.get(user=user)
    assert next(s for s in state.steps if s["key"] == "identity")["status"] == "completed"
    assert events_of("verification.submitted") == [{"case_id": str(case.pk), "user_id": str(user.pk), "attempt": 1}]
    row = AuditLog.objects.get(action="verification.submitted")
    assert set(row.data) == {"case_id", "user_id", "attempt"}


def test_onbd_t41_no_image_reaches_an_ai_provider_without_the_agreement(fake_identity, set_setting) -> None:
    user = pending_user()
    submit(api(user), user)
    with respx.mock(assert_all_called=False) as router:  # no routes: any outbound HTTP would fail the test
        case = run_checks(str(case_of(user).pk))
        assert not router.calls
    assert fake_identity.calls == [] and case.check_mode == "non_ai" and case.status == "needs_review"
    set_setting("KYC_AI_ZERO_RETENTION_AGREEMENT", True)
    other = pending_user()
    submit(api(other), other)
    with respx.mock(assert_all_called=False) as router:
        second = run_checks(str(case_of(other).pk))
        assert not router.calls
    assert len(fake_identity.calls) == 1 and second.check_mode == "ai_provider"
    assert all(set(c["images"]) == {"id_front", "id_back", "selfie"} for c in fake_identity.calls)


@pytest.mark.parametrize(
    ("scripted", "threshold", "status", "confidence"),
    [
        (result(0.95), None, "auto_passed", "0.950"),
        (result(0.95, legibility=CheckOutcome("fail", 0.4)), None, "needs_review", "0.400"),
        (result(0.95, face_match=CheckOutcome("uncertain", 0.7)), None, "needs_review", "0.700"),
        (result(0.84), None, "needs_review", "0.840"),
        (result(0.85), None, "auto_passed", "0.850"),
        (result(0.88, doc_type=CheckOutcome("pass", 0.97)), "0.90", "needs_review", "0.880"),
        (result(0.95, doc_type=CheckOutcome("pass", 0.91)), "0.90", "auto_passed", "0.910"),
    ],
)
def test_onbd_t42_outcome_rules(fake_identity, agreement, set_setting, scripted, threshold, status, confidence) -> None:
    if threshold:
        set_setting("kyc_confidence_threshold", Decimal(threshold))
    fake_identity.script(scripted)
    user = pending_user()
    submit(api(user), user)
    case = run_checks(str(case_of(user).pk))
    assert case.status == status and str(case.confidence) == confidence


@pytest.mark.parametrize(
    "error",
    [ProviderError("down"), ProviderUnavailable("breaker open"), ProviderNotConfigured("no provider")],
    ids=["error", "breaker_open", "not_configured"],
)
def test_onbd_t43_provider_failure_falls_back(fake_identity, agreement, error) -> None:
    fake_identity.script(error)
    user = pending_user()
    assert submit(api(user), user).status_code == 201  # submission is never blocked
    case = run_checks(str(case_of(user).pk))
    assert case.check_mode == "non_ai" and case.status == "needs_review"


def test_onbd_t44_non_ai_checks() -> None:
    good = jpeg()
    assert non_ai.run(id_front=good, id_back=good, document_type="state_id").checks["legibility"].result == "pass"
    blank = non_ai.run(id_front=jpeg(blank=True), id_back=good, document_type="state_id")
    assert blank.checks["legibility"].result == "fail"
    small = non_ai.run(id_front=jpeg(500, 300), id_back=good, document_type="state_id")
    assert small.checks["legibility"].result == "fail"
    odd = non_ai.run(id_front=jpeg(1400, 1300), id_back=good, document_type="state_id")
    assert odd.checks["doc_type"].result == "uncertain"
    unreadable = non_ai.run(id_front=b"not an image", id_back=good, document_type="state_id")
    assert unreadable.checks["legibility"].result == "fail"
    for outcome in (non_ai.run(id_front=good, id_back=good, document_type="passport"), blank, small, odd):
        assert {k: v.result for k, v in outcome.checks.items() if k in ("name_match", "dob_match", "face_match")} == {
            "name_match": "uncertain",
            "dob_match": "uncertain",
            "face_match": "uncertain",
        }


def test_onbd_t44_non_ai_never_auto_passes(fake_identity) -> None:
    user = pending_user()
    submit(api(user), user)
    assert run_checks(str(case_of(user).pk)).status == "needs_review"


def test_onbd_t45_one_open_case_and_resubmission(fake_identity, kyc_admin) -> None:
    user = pending_user()
    client = api(user)
    first = submit(client, user)
    assert first.status_code == 201
    again = submit(client, user)
    assert again.status_code == 409 and code(again) == "verification_already_open"
    case = run_checks(str(case_of(user).pk))
    done = kyc_admin.post(
        f"/api/v1/admin/verifications/{case.pk}/decision",
        {"decision": "reject", "reason": "The photo is unreadable."},
        format="json",
    )
    assert done.status_code == 200
    user.refresh_from_db()
    assert user.status == UserStatus.REJECTED
    second = submit(client, user)
    assert second.status_code == 201 and second.json()["attempt"] == 2
    user.refresh_from_db()
    assert user.status == UserStatus.PENDING_VERIFICATION
    assert VerificationCase.objects.filter(user=user).count() == 2


@pytest.mark.django_db(transaction=True)
def test_onbd_t45_parallel_submits_create_one_case(fake_identity) -> None:
    user = pending_user()
    bodies = [{"id_document_type": "state_id", **images(user)} for _ in range(2)]
    clients = [api(user), api(user)]

    def post(args):
        c, body = args
        try:
            return c.post(VERIFY, body, format="json").status_code
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(post, zip(clients, bodies, strict=True)))
    assert statuses == [201, 409]
    assert VerificationCase.objects.filter(user=user).count() == 1


def test_onbd_t46_user_view(fake_identity, kyc_admin) -> None:
    user = pending_user()
    client = api(user)
    r = client.get(VERIFY)
    assert r.status_code == 404 and code(r) == "not_found"
    submit(client, user)
    case = run_checks(str(case_of(user).pk))
    body = client.get(VERIFY).json()
    assert body["status"] == "needs_review" and body["reason"] == ""
    for forbidden in ("checks", "confidence", "documents", "check_mode", "score", "documents_ids"):
        assert forbidden not in body
    assert str(case.documents["selfie"]) not in json.dumps(body)
    assert client.get("/api/v1/auth/me").json()["next_step"] == "await_verification"
    kyc_admin.post(
        f"/api/v1/admin/verifications/{case.pk}/decision",
        {"decision": "reject", "reason": "The photo is unreadable."},
        format="json",
    )
    rejected = client.get(VERIFY).json()
    assert rejected["status"] == "rejected" and rejected["reason"] == "The photo is unreadable."
    assert client.get("/api/v1/auth/me").json()["next_step"] == "identity"


def test_onbd_t47_document_requested_reupload(fake_identity, kyc_admin) -> None:
    user = pending_user()
    client = api(user)
    submit(client, user)
    case = run_checks(str(case_of(user).pk))
    old_hashes = dict(case.image_hashes)
    old_selfie = case.documents["selfie"]
    kyc_admin.post(
        f"/api/v1/admin/verifications/{case.pk}/decision",
        {"decision": "request_document", "reason": "Please retake the selfie.", "kinds": ["selfie"]},
        format="json",
    )
    shown = client.get(VERIFY).json()
    assert shown["status"] == "document_requested" and shown["requested_documents"] == ["selfie"]
    assert shown["reason"] == "Please retake the selfie."
    missing = client.post(VERIFY, {"id_document_type": "drivers_licence"}, format="json")
    assert missing.status_code == 400 and "selfie" in details(missing)["fields"]
    front = str(upload_doc(user, "id_front", jpeg(1300, 900), "image/jpeg").pk)
    wrong = client.post(VERIFY, {"id_front": front}, format="json")
    assert wrong.status_code == 400  # only the requested kind may be replaced
    new_selfie = str(upload_doc(user, "selfie", jpeg(1300, 900), "image/jpeg").pk)
    r = client.post(VERIFY, {"selfie": new_selfie}, format="json")
    assert r.status_code == 200 and r.json()["status"] == "submitted"
    stored = VerificationCase.objects.get(pk=case.pk)
    assert stored.superseded_documents == [old_selfie] and stored.documents["selfie"] == new_selfie
    assert set(old_hashes) <= set(stored.image_hashes)  # old hashes are kept
    assert stored.status == "submitted" and stored.requested_documents == []
    assert len(events_of("verification.resubmitted")) == 1
    assert VerificationCase.objects.filter(user=user).count() == 1
    assert User.objects.get(pk=user.pk).status == UserStatus.PENDING_VERIFICATION


@pytest.mark.parametrize("role", [Role.FOUNDER, Role.INVESTOR, Role.ENGINEER])
def test_onbd_t47a_only_an_admin_approval_activates(fake_identity, agreement, kyc_admin, role) -> None:
    user = pending_user(role)
    client = api(user)
    assert submit(client, user).status_code == 201

    def assert_still_waiting(case_status):
        assert case_of(user).status == case_status
        r = client.post(f"{VERIFY}/continue")
        assert r.status_code == 409 and code(r) == "workspace_not_ready"
        assert User.objects.get(pk=user.pk).status == UserStatus.PENDING_VERIFICATION

    assert_still_waiting("submitted")
    case = run_checks(str(case_of(user).pk))
    assert_still_waiting("auto_passed")
    approved = kyc_admin.post(
        f"/api/v1/admin/verifications/{case.pk}/decision",
        {"decision": "approve", "reason": "Documents match the profile."},
        format="json",
    )
    assert approved.status_code == 200
    assert User.objects.get(pk=user.pk).status == UserStatus.ACTIVE
    assert client.post(f"{VERIFY}/continue").status_code == (204 if role == Role.FOUNDER else 409)


@pytest.mark.parametrize(
    ("decision", "status"),
    [("reject", UserStatus.REJECTED), ("request_document", UserStatus.PENDING_VERIFICATION)],
)
def test_onbd_t47b_review_of_an_account_activated_before_approval(fake_identity, kyc_admin, decision, status) -> None:
    """Accounts activated on submission by an earlier release can still be reviewed and lose access."""
    user = pending_user()
    submit(api(user), user)
    case = run_checks(str(case_of(user).pk))
    User.objects.filter(pk=user.pk).update(status=UserStatus.ACTIVE)
    body = {"decision": decision, "reason": "The photo is unreadable."}
    if decision == "request_document":
        body["kinds"] = ["selfie"]
    r = kyc_admin.post(f"/api/v1/admin/verifications/{case.pk}/decision", body, format="json")
    assert r.status_code == 200
    assert User.objects.get(pk=user.pk).status == status
