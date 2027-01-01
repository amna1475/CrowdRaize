"""Submitting identity documents (ONBD-F06): new cases, re-uploads after a document request, and the user's view."""

from typing import Any
from uuid import UUID

from django.db import IntegrityError, transaction

from crowdraise import events
from crowdraise.accounts import status as accounts
from crowdraise.accounts.models import Role, User, UserStatus
from crowdraise.audit import services as audit
from crowdraise.files.models import Document
from crowdraise.onboarding import profiles, wizard
from crowdraise.onboarding.models import OPEN_CASE_STATUSES, VerificationCase
from crowdraise.platform.errors import DomainError

KINDS = ("id_front", "id_back", "selfie")
ID_TYPES = tuple(VerificationCase.IdType.values)


@transaction.atomic
def continue_to_workspace(user: User) -> None:
    """Open the workspace of a founder whose latest case an admin approved. Submitting documents is not enough: until
    the review ends the account stays `pending_verification` (module rules 3 and 8)."""
    case = VerificationCase.objects.select_for_update().filter(user=user).order_by("-attempt").first()
    current = User.objects.select_for_update().get(pk=user.pk)
    if (
        current.role != Role.FOUNDER
        or current.status not in (UserStatus.PENDING_VERIFICATION, UserStatus.ACTIVE)
        or case is None
        or case.status != VerificationCase.Status.APPROVED
    ):
        raise DomainError(
            "workspace_not_ready", "Your workspace is not ready. Check your verification status and try again.", 409
        )
    accounts.set_status(current, UserStatus.ACTIVE, actor=current, reason="continued after identity approval")


def _fields_error(
    fields: dict[str, list[str]], code: str = "validation_error", message: str = "Invalid input."
) -> DomainError:
    return DomainError(code, message, 400, {"fields": fields})


def _parse(body: dict[str, Any]) -> dict[str, UUID]:
    found: dict[str, UUID] = {}
    errors: dict[str, list[str]] = {}
    for kind in KINDS:
        if body.get(kind) in (None, ""):
            continue
        try:
            found[kind] = UUID(str(body[kind]))
        except ValueError:
            errors[kind] = ["Enter a valid document id."]
    if errors:
        raise _fields_error(errors)
    return found


def _load(user: User, ids: dict[str, UUID], keep: dict[str, str]) -> dict[str, Document]:
    """The documents for `ids`, checked together so every problem is reported at once."""
    documents: dict[str, Document] = {}
    wrong_kind: dict[str, list[str]] = {}
    not_ready: dict[str, Any] = {}
    reused: dict[str, list[str]] = {}
    for kind, document_id in ids.items():
        document = Document.objects.filter(pk=document_id, owner=user, deleted_at__isnull=True).first()
        if document is None:
            raise DomainError("not_found", "Not found.", 404)
        if document.kind != kind:
            wrong_kind[kind] = [f"This file must be uploaded as {kind}."]
        elif document.scan_status != Document.ScanStatus.CLEAN:
            not_ready[kind] = document.scan_status
        elif (
            str(document.pk) != keep.get(kind)
            and VerificationCase.objects.filter(image_hashes__has_key=str(document.pk)).exists()
        ):
            reused[kind] = ["This file was already used for a verification."]
        documents[kind] = document
    if wrong_kind or reused:
        raise _fields_error({**wrong_kind, **reused})
    if not_ready:
        raise DomainError(
            "document_not_ready",
            "A file is not ready yet.",
            400,
            {"fields": {k: [f"scan_status: {s}"] for k, s in not_ready.items()}, "scan_status": not_ready},
        )
    return documents


def _check_user(user: User) -> None:
    profiles.role_of(user)
    if user.status == UserStatus.ACTIVE:
        raise DomainError("already_verified", "Your identity is already verified.", 409)
    if user.status == UserStatus.PENDING_ONBOARDING:
        steps = wizard.state(user).steps
        missing = [s["key"] for s in steps if s["key"] not in ("identity", "cv") and s["status"] != "completed"]
        raise DomainError(
            "onboarding_incomplete", "Finish your profile before verifying.", 409, {"missing_steps": missing}
        )


def submit(user: User, body: dict[str, Any]) -> tuple[VerificationCase, bool]:
    """`(case, created)`: a new case, or the re-upload that answers a document request."""
    _check_user(user)
    ids = _parse(body)
    id_type = body.get("id_document_type")
    with transaction.atomic():
        open_case = (
            VerificationCase.objects.select_for_update().filter(user=user, status__in=OPEN_CASE_STATUSES).first()
        )
        if open_case is not None and open_case.status != VerificationCase.Status.DOCUMENT_REQUESTED:
            raise DomainError(
                "verification_already_open",
                "You already have a verification in progress.",
                409,
                {"case_id": str(open_case.pk)},
            )
        if open_case is not None:
            return _resubmit(user, open_case, ids, id_type), False
        errors = {k: ["This field is required."] for k in KINDS if k not in ids}
        if id_type not in ID_TYPES:
            errors["id_document_type"] = [f"Choose one of: {', '.join(ID_TYPES)}."]
        if errors:
            raise _fields_error(errors)
        documents = _load(user, ids, {})
        last = VerificationCase.objects.filter(user=user).order_by("-attempt").first()
        try:
            case = VerificationCase.objects.create(
                user=user,
                attempt=(last.attempt if last else 0) + 1,
                id_document_type=str(id_type),
                documents={k: str(d.pk) for k, d in documents.items()},
                image_hashes={str(d.pk): d.sha256 for d in documents.values()},
            )
        except IntegrityError:
            raise DomainError(
                "verification_already_open", "You already have a verification in progress.", 409
            ) from None
        if user.status == UserStatus.REJECTED:
            accounts.set_status(user, UserStatus.PENDING_VERIFICATION, actor=user, reason="verification resubmitted")
        wizard.mark_step(user, "identity", "completed")
        events.emit(
            "verification.submitted",
            {"case_id": str(case.pk), "user_id": str(user.pk), "attempt": case.attempt},
            dedupe_key=f"verification.submitted:{case.pk}",
        )
        audit.record(
            actor=user,
            action="verification.submitted",
            target_type="verification_case",
            target_id=case.pk,
            data={"case_id": str(case.pk), "user_id": str(user.pk), "attempt": case.attempt},
        )
        _schedule(case)
    return case, True


def _resubmit(user: User, case: VerificationCase, ids: dict[str, UUID], id_type: Any) -> VerificationCase:
    requested = list(case.requested_documents)
    missing = {k: ["Upload a new file for this document."] for k in requested if k not in ids}
    if missing:
        raise _fields_error(missing)
    for kind in set(KINDS) - set(requested):
        if kind in ids and str(ids[kind]) != case.documents.get(kind):
            raise _fields_error({kind: ["This document was not requested again."]})
    documents = _load(user, {k: ids[k] for k in requested}, case.documents)
    for kind in requested:
        old = case.documents.get(kind)
        if old:
            case.superseded_documents = [*case.superseded_documents, old]
        case.documents[kind] = str(documents[kind].pk)
        case.image_hashes[str(documents[kind].pk)] = documents[kind].sha256
    if id_type in ID_TYPES:
        case.id_document_type = id_type
    case.requested_documents = []
    case.status = VerificationCase.Status.SUBMITTED
    case.queued_at = None
    case.save()
    wizard.mark_step(user, "identity", "completed")
    events.emit(
        "verification.resubmitted",
        {"case_id": str(case.pk), "user_id": str(user.pk)},
        dedupe_key=f"verification.resubmitted:{case.pk}:{len(case.superseded_documents)}",
    )
    audit.record(
        actor=user,
        action="verification.resubmitted",
        target_type="verification_case",
        target_id=case.pk,
        data={"case_id": str(case.pk), "user_id": str(user.pk)},
    )
    _schedule(case)
    return case


def _schedule(case: VerificationCase) -> None:
    from crowdraise.onboarding.tasks import run_identity_checks

    case_id = str(case.pk)
    transaction.on_commit(lambda: run_identity_checks.delay(case_id))


def latest_view(user: User) -> dict[str, Any]:
    case = VerificationCase.objects.filter(user=user).order_by("-attempt").first()
    if case is None:
        raise DomainError("not_found", "Not found.", 404)
    shown = case.status in (VerificationCase.Status.REJECTED, VerificationCase.Status.DOCUMENT_REQUESTED)
    return {
        "id": str(case.pk),
        "status": case.status,
        "attempt": case.attempt,
        "id_document_type": case.id_document_type,
        "reason": case.reason if shown else "",
        "requested_documents": case.requested_documents,
        "submitted_at": case.created_at,
        "decided_at": case.decided_at,
        "pending_notice_sent": case.pending_notice_sent_at is not None,
    }
