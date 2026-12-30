from typing import Any, cast
from uuid import UUID

from django.utils import timezone
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise import contracts
from crowdraise.accounts.models import Role, User
from crowdraise.auth.models import effective_permissions
from crowdraise.auth.permissions import (
    ADMIN_BASE_PERMISSIONS,
    HasAdminPermission,
    HasRole,
    IsActiveUser,
    admin_profile_of,
)
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.contracts import constants as cc
from crowdraise.contracts.models import Contract
from crowdraise.files.models import Document
from crowdraise.funding import fees
from crowdraise.milestones import constants as c
from crowdraise.milestones import holds, payouts, services, statements
from crowdraise.milestones.api import serializers as s
from crowdraise.milestones.models import Milestone, Payout, PayoutAccount, Release
from crowdraise.platform.errors import DomainError
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle

_CONTRACT = "6f1c2a4e-9d3b-4c1a-8e2f-1a2b3c4d5e6f"


def _not_found() -> DomainError:
    return DomainError("not_found", "Not found.", 404)


def readable_contract(user: User, contract_id: str) -> Contract:
    """The contract for a party to it, or an admin with the contracts or monitoring permission; else 404."""
    try:
        return contracts.for_participant(user, contract_id, allow_admin=False)
    except DomainError as exc:
        if exc.code != "not_found":
            raise
    profile = admin_profile_of(user)
    if (
        profile is None
        or profile.deactivated_at is not None
        or not (effective_permissions(profile) & c.ADMIN_READ_AREAS)
    ):
        raise _not_found()
    try:
        pk = UUID(str(contract_id))
    except ValueError:
        raise _not_found() from None
    contract = Contract.objects.filter(pk=pk).first()
    if contract is None:
        raise _not_found()
    return contract


def evidence_documents(milestones: list[Milestone]) -> dict[str, Document]:
    """The evidence documents of `milestones`, by id, in one query."""
    ids = {doc_id for m in milestones for doc_id in (m.evidence or {}).get("documents", [])}
    if not ids:
        return {}
    return {str(d.pk): d for d in Document.objects.filter(pk__in=ids)}


def _evidence(milestone: Milestone, documents: dict[str, Document]) -> dict[str, Any] | None:
    if not milestone.evidence:
        return None
    files = [documents[i] for i in milestone.evidence.get("documents", []) if i in documents]
    return {
        "text": milestone.evidence.get("text", ""),
        "documents": [
            {"id": d.pk, "filename": d.filename, "size_bytes": d.size, "content_type": d.mime or d.declared_mime}
            for d in files
        ],
    }


def normal_releases(milestones: list[Milestone]) -> dict[Any, Release]:
    """The normal (not dispute-bound) release of each milestone, with its payout, in one query (MILE-F05)."""
    if not milestones:
        return {}
    rows = Release.objects.select_related("payout").filter(
        milestone_id__in=[m.pk for m in milestones], dispute_id__isnull=True
    )
    return {r.milestone_id: r for r in rows}


def _release(release: Release | None) -> dict[str, Any] | None:
    if release is None:
        return None
    payout = getattr(release, "payout", None)
    return {
        "id": release.pk,
        "gross_minor": release.gross_minor,
        "fee_minor": release.fee_minor,
        "net_minor": release.net_minor,
        "status": release.status,
        "waiting_reason": release.waiting_reason,
        "payout_status": payout.status if payout is not None else None,
    }


def milestone_row(
    milestone: Milestone,
    *,
    founder_pct: Any,
    documents: dict[str, Document],
    releases: dict[Any, Release],
    payout_hold_until: Any = ...,
) -> dict[str, Any]:
    if payout_hold_until is ...:
        payout_hold_until = holds.active_hold_until(Contract.objects.get(pk=milestone.contract_id).founder_id)
    unreleased = milestone.unreleased_minor
    fee = fees.fee_at(unreleased, founder_pct) if unreleased > 0 else 0
    return {
        "id": milestone.pk,
        "seq": milestone.seq,
        "title": milestone.title,
        "description": milestone.description,
        "status": milestone.status,
        "currency": milestone.currency,
        "release_amount_minor": milestone.release_amount_minor,
        "released_amount_minor": milestone.released_amount_minor,
        "founder_fee_minor": fee,
        "net_to_founder_minor": unreleased - fee,
        "due_at": milestone.due_at,
        "submitted_at": milestone.submitted_at,
        "review_deadline_at": milestone.review_deadline_at,
        "decided_at": milestone.decided_at,
        "decision_reason": milestone.decision_reason,
        "evidence": _evidence(milestone, documents),
        "is_overdue": timezone.now() > milestone.due_at and milestone.status not in c.CLOSED,
        "release": _release(releases.get(milestone.pk)),
        "payout_hold_until": payout_hold_until,
    }


_MILESTONE_EXAMPLE = {
    "id": "3b8f6c1d-2a4e-4f5a-9c7b-1d2e3f4a5b6c",
    "seq": 1,
    "title": "MVP launch",
    "description": "",
    "status": "pending",
    "currency": "USD",
    "release_amount_minor": 5000000,
    "released_amount_minor": 0,
    "founder_fee_minor": 50000,
    "net_to_founder_minor": 4950000,
    "due_at": "2027-03-31T23:59:59Z",
    "submitted_at": None,
    "review_deadline_at": None,
    "decided_at": None,
    "decision_reason": "",
    "evidence": None,
    "release": None,
    "is_overdue": False,
    "payout_hold_until": None,
}


class ContractMilestonesView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="contracts_milestones",
        summary="Milestones of a contract",
        description=(
            "The contract's milestone schedule, in order, created from the signed terms when the contract enters "
            "AWAITING_FUNDING (empty before that). `founder_fee_minor` is the founder's platform fee on what is still "
            "unreleased (rounded half up) and `net_to_founder_minor` what the founder would receive. Founder, "
            "investor, or an admin with the contracts or monitoring permission; others 404."
        ),
        responses={
            200: s.MilestoneListSerializer,
            404: error_response("404 error.", error_example("not_found", "Not found.", {}, "404")),
        },
        examples=[
            OpenApiExample(
                "two_milestones_100000_usd",
                summary="A $100,000.00 contract with two milestones of $50,000.00",
                value={
                    "results": [
                        _MILESTONE_EXAMPLE,
                        {
                            **_MILESTONE_EXAMPLE,
                            "id": "4c9a7d2e-3b5f-4a6b-8d8c-2e3f4a5b6c7d",
                            "seq": 2,
                            "title": "First paying customers",
                            "due_at": "2027-09-30T23:59:59Z",
                        },
                    ],
                    "next_cursor": None,
                },
                response_only=True,
                status_codes=["200"],
            ),
        ],
    )
    def get(self, request: Request, contract_id: str) -> Response:
        contract = readable_contract(cast("User", request.user), contract_id)
        rows = list(Milestone.objects.filter(contract=contract).order_by("seq"))
        founder_pct = fees.rates_for(contract).founder_pct if rows else None
        documents = evidence_documents(rows)
        releases = normal_releases(rows)
        hold_until = holds.active_hold_until(contract.founder_id) if rows else None
        body: dict[str, object] = {
            "results": [
                milestone_row(
                    m, founder_pct=founder_pct, documents=documents, releases=releases, payout_hold_until=hold_until
                )
                for m in rows
            ],
            "next_cursor": None,
        }
        return Response(s.MilestoneListSerializer(body).data)


_SUBMIT_ERRORS: dict[str, tuple[str, int, dict[str, Any]]] = {
    "validation_error": (
        "Some fields are invalid.",
        400,
        {"fields": {"text": ["Enter 20 to 5000 characters."]}},
    ),
    "idempotency_key_required": ("This request needs an Idempotency-Key header.", 400, {}),
    "forbidden_role": ("Only the founder can submit milestone evidence.", 403, {}),
    "not_found": ("Not found.", 404, {}),
    "contract_not_active": ("Evidence can only be submitted while the contract is active.", 409, {}),
    "contract_on_hold": ("This contract is on hold.", 409, {}),
    "dispute_open": ("This contract has an open dispute.", 409, {}),
    "invalid_status_transition": ("This milestone can't take evidence now.", 409, {"status": "submitted"}),
}


def _error_responses(errors: dict[str, tuple[str, int, dict[str, Any]]]) -> dict[int, Any]:
    by_status: dict[int, list[OpenApiExample]] = {}
    for code, (message, status, details) in errors.items():
        by_status.setdefault(status, []).append(error_example(code, message, details, str(status)))
    return {status: error_response(f"{status} error.", *examples) for status, examples in sorted(by_status.items())}


class MilestoneSubmitView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="milestones_submit",
        summary="Submit milestone evidence",
        description=(
            "The founder says a milestone is done: 20-5000 characters of text and up to 10 clean `milestone_evidence` "
            "documents (upload them first). The contract must be ACTIVE, not on hold and without an open dispute; the "
            "milestone `pending` or `rejected`. Starts the investor's review window (`review_deadline_at`, 7 days by "
            "default) and notifies the investor. Needs an `Idempotency-Key`. Founder only: the investor gets 403, "
            "everyone else 404."
        ),
        request=s.SubmitEvidenceSerializer,
        responses={200: s.MilestoneSerializer, **_error_responses(_SUBMIT_ERRORS)},
        examples=[
            OpenApiExample(
                "submit",
                value={
                    "text": "The MVP is live at app.example.com with sign-up, billing and the first two workflows.",
                    "document_ids": ["9d2e3f4a-5b6c-4d7e-8f9a-0b1c2d3e4f5a"],
                },
                request_only=True,
            ),
            OpenApiExample(
                "submitted",
                value={
                    **_MILESTONE_EXAMPLE,
                    "status": "submitted",
                    "submitted_at": "2027-03-20T10:00:00Z",
                    "review_deadline_at": "2027-03-27T10:00:00Z",
                    "evidence": {
                        "text": "The MVP is live at app.example.com with sign-up, billing and the first two workflows.",
                        "documents": [
                            {
                                "id": "9d2e3f4a-5b6c-4d7e-8f9a-0b1c2d3e4f5a",
                                "filename": "launch-report.pdf",
                                "size_bytes": 248133,
                                "content_type": "application/pdf",
                            }
                        ],
                    },
                },
                response_only=True,
                status_codes=["200"],
            ),
        ],
    )
    @idempotent()
    def post(self, request: Request, milestone_id: str) -> Response:
        data = request.data if isinstance(request.data, dict) else {}
        milestone = services.submit(
            milestone_id,
            cast("User", request.user),
            text=data.get("text"),
            document_ids=data.get("document_ids"),
        )
        documents = evidence_documents([milestone])
        releases = normal_releases([milestone])
        row = milestone_row(
            milestone,
            founder_pct=fees.rates_for(milestone.contract).founder_pct,
            documents=documents,
            releases=releases,
        )
        return Response(s.MilestoneSerializer(row).data)


# --- MILE-F03: approval, rejection and escalation -----------------------------------------------------------------

_REASON_ERROR = {"fields": {"reason": ["Enter 10 to 1000 characters."]}}
_DECIDE_ERRORS: dict[str, tuple[str, int, dict[str, Any]]] = {
    "validation_error": ("Some fields are invalid.", 400, _REASON_ERROR),
    "idempotency_key_required": ("This request needs an Idempotency-Key header.", 400, {}),
    "forbidden_role": ("Only the investor can decide on milestone evidence.", 403, {}),
    "not_found": ("Not found.", 404, {}),
    "milestone_escalated": ("An Admin is deciding this milestone now.", 409, {}),
    "contract_not_active": ("Milestones can only be decided while the contract is active.", 409, {}),
    "dispute_open": ("This contract has an open dispute.", 409, {}),
    "invalid_status_transition": ("This milestone can't be decided now.", 409, {"status": "approved"}),
}
_ADMIN_DECIDE_ERRORS = {
    k: v for k, v in _DECIDE_ERRORS.items() if k not in ("forbidden_role", "milestone_escalated")
} | {"forbidden_role": ("You don't have the contracts permission.", 403, {})}

_APPROVED_EXAMPLE = {
    **_MILESTONE_EXAMPLE,
    "status": "approved",
    "submitted_at": "2027-03-20T10:00:00Z",
    "review_deadline_at": "2027-03-27T10:00:00Z",
    "decided_at": "2027-03-22T09:30:00Z",
}
_REJECTED_EXAMPLE = {
    **_APPROVED_EXAMPLE,
    "status": "rejected",
    "decision_reason": "The launch report does not show any paying users yet.",
}


def _decided(request: Request, milestone_id: str, decision: str, *, as_admin: bool = False) -> Response:
    data = request.data if isinstance(request.data, dict) else {}
    milestone = services.decide(
        milestone_id,
        cast("User", request.user),
        decision=decision,
        reason=data.get("reason"),
        as_admin=as_admin,
    )
    documents = evidence_documents([milestone])
    releases = normal_releases([milestone])
    row = milestone_row(
        milestone, founder_pct=fees.rates_for(milestone.contract).founder_pct, documents=documents, releases=releases
    )
    return Response(s.MilestoneSerializer(row).data)


class MilestoneApproveView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="milestones_approve",
        summary="Approve milestone evidence",
        description=(
            "The investor accepts the founder's evidence. The milestone becomes `approved` and its release starts "
            "(you are told when the money has moved). `reason` is optional (10-1000 characters when given). Needs an "
            "`Idempotency-Key`; approving an approved milestone with a new key is 409. Investor only: the founder gets "
            "403, everyone else 404. After the review window an Admin decides (409 `milestone_escalated`)."
        ),
        request=s.ApproveSerializer,
        responses={200: s.MilestoneSerializer, **_error_responses(_DECIDE_ERRORS)},
        examples=[
            OpenApiExample("approve", value={}, request_only=True),
            OpenApiExample("approved", value=_APPROVED_EXAMPLE, response_only=True, status_codes=["200"]),
        ],
    )
    @idempotent()
    def post(self, request: Request, milestone_id: str) -> Response:
        return _decided(request, milestone_id, c.APPROVE)


class MilestoneRejectView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="milestones_reject",
        summary="Reject milestone evidence",
        description=(
            "The investor sends the evidence back with a reason (10-1000 characters) the founder will see. The "
            "founder can submit new evidence. Needs an `Idempotency-Key`. Investor only: the founder gets 403, "
            "everyone else 404."
        ),
        request=s.RejectSerializer,
        responses={200: s.MilestoneSerializer, **_error_responses(_DECIDE_ERRORS)},
        examples=[
            OpenApiExample(
                "reject",
                value={"reason": "The launch report does not show any paying users yet."},
                request_only=True,
            ),
            OpenApiExample("rejected", value=_REJECTED_EXAMPLE, response_only=True, status_codes=["200"]),
        ],
    )
    @idempotent()
    def post(self, request: Request, milestone_id: str) -> Response:
        return _decided(request, milestone_id, c.REJECT)


class EscalatedPagination(CursorPagination):
    ordering = ("review_deadline_at", "id")


class AdminEscalatedMilestonesView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission("contracts"))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="admin_milestones_escalated",
        summary="Milestones waiting for an Admin decision",
        description=(
            "Milestones whose investor did not review the evidence in time, oldest review deadline first. Decide "
            "with `POST /admin/milestones/{id}/decision`. Admins with the contracts permission (and 2FA)."
        ),
        parameters=[
            OpenApiParameter("cursor", str, description="Opaque cursor from the previous page's next_cursor."),
            OpenApiParameter("limit", int, description="Page size, 1-100 (default 20)."),
        ],
        responses={
            200: s.EscalatedMilestoneListSerializer,
            403: error_response(
                "403 error.", error_example("forbidden_role", "You don't have the contracts permission.", {}, "403")
            ),
        },
        examples=[
            OpenApiExample(
                "one_escalated",
                value={
                    "results": [
                        {
                            **_MILESTONE_EXAMPLE,
                            "status": "escalated",
                            "submitted_at": "2027-03-20T10:00:00Z",
                            "review_deadline_at": "2027-03-27T10:00:00Z",
                            "contract_id": _CONTRACT,
                            "startup_name": "Acme Robotics",
                            "investor_id": "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
                            "founder_id": "8b2c3d4e-5f6a-4b7c-9d8e-0f1a2b3c4d5e",
                            "escalated_at": "2027-03-27T10:15:00Z",
                        }
                    ],
                    "next_cursor": None,
                },
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    def get(self, request: Request) -> Response:
        paginator = EscalatedPagination()
        queryset = Milestone.objects.filter(status=c.ESCALATED).select_related("contract__startup")
        page = list(paginator.paginate_queryset(queryset, request, view=self) or [])
        documents = evidence_documents(page)
        releases = normal_releases(page)
        rates: dict[Any, Any] = {}
        rows: list[Any] = []
        for milestone in page:
            contract = milestone.contract
            if contract.pk not in rates:
                rates[contract.pk] = fees.rates_for(contract).founder_pct
            rows.append(
                {
                    **milestone_row(milestone, founder_pct=rates[contract.pk], documents=documents, releases=releases),
                    "contract_id": contract.pk,
                    "startup_name": contract.startup.name,
                    "investor_id": contract.investor_id,
                    "founder_id": contract.founder_id,
                    "escalated_at": milestone.escalated_at,
                }
            )
        return paginator.get_paginated_response(s.EscalatedMilestoneSerializer(cast("Any", rows), many=True).data)


class AdminMilestoneDecisionView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission("contracts"))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="admin_milestones_decision",
        summary="Admin decision on an escalated milestone",
        description=(
            "Approve or reject a milestone the investor did not review in time (`escalated`, or `submitted` past its "
            "review deadline). A reason of 10-1000 characters is required for both. Same rules as the investor's "
            "decision otherwise. Needs an `Idempotency-Key`. Admins with the contracts permission (and 2FA)."
        ),
        request=s.AdminDecisionSerializer,
        responses={200: s.MilestoneSerializer, **_error_responses(_ADMIN_DECIDE_ERRORS)},
        examples=[
            OpenApiExample(
                "approve",
                value={"decision": "approve", "reason": "Evidence shows the launch; the investor did not respond."},
                request_only=True,
            ),
            OpenApiExample("approved", value=_APPROVED_EXAMPLE, response_only=True, status_codes=["200"]),
        ],
    )
    @idempotent()
    def post(self, request: Request, milestone_id: str) -> Response:
        data = request.data if isinstance(request.data, dict) else {}
        return _decided(request, milestone_id, data.get("decision"), as_admin=True)  # type: ignore[arg-type]


# --- MILE-F04: founder payout onboarding --------------------------------------------------------------------------

_ELIGIBILITY_DETAILS = {"country": "FR", "supported_countries": ["US"]}
_ONBOARDING_ERRORS: dict[str, tuple[str, int, dict[str, Any]]] = {
    "idempotency_key_required": ("This request needs an Idempotency-Key header.", 400, {}),
    "forbidden_role": ("Your account type can't do this.", 403, {}),
    "country_required": ("Add your country first.", 403, {"country": None, "supported_countries": ["US"]}),
    "country_not_supported": ("Money features aren't available in your country yet.", 403, _ELIGIBILITY_DETAILS),
    "state_required": ("Add your US state first.", 403, {"country": "US", "supported_countries": ["US"]}),
}
_PAYOUT_ACCOUNT_ERRORS: dict[str, tuple[str, int, dict[str, Any]]] = {
    "forbidden_role": ("Your account type can't do this.", 403, {}),
    "not_found": ("Not found.", 404, {}),
}


def _payout_account_row(account: PayoutAccount) -> dict[str, Any]:
    return {
        "status": account.status,
        "bank_last4": account.bank_last4,
        "onboarded_at": account.onboarded_at,
        "hold_until": holds.active_hold_until(account.user_id),  # MILE-F11
    }


class PayoutOnboardingView(APIView):
    permission_classes = (IsActiveUser, HasRole(Role.FOUNDER, Role.INVESTOR))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="payouts_onboarding",
        summary="Start payout account onboarding",
        description=(
            "Creates the user's payout account at the payment provider (once; later calls reuse it) and returns a "
            "link to the provider's hosted onboarding, where they add and verify a bank account. Send the "
            "user to `onboarding_url`; they come back to `/settings/payouts?result=return` (or `?result=refresh` "
            "if the link expired). `status` is the account's state right now. Founders (for releases) and investors "
            "(for distributions) in a supported country only. "
            "Needs an `Idempotency-Key`."
        ),
        request=None,
        responses={200: s.PayoutOnboardingSerializer, **_error_responses(_ONBOARDING_ERRORS)},
        examples=[
            OpenApiExample(
                "onboarding",
                value={"onboarding_url": "https://connect.example.com/setup/acct_1PqR2s", "status": "pending"},
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    @idempotent()
    def post(self, request: Request) -> Response:
        user = cast("User", request.user)
        url = payouts.start_onboarding(user)
        account = PayoutAccount.objects.get(user=user)
        return Response(s.PayoutOnboardingSerializer({"onboarding_url": url, "status": account.status}).data)


class PayoutAccountView(APIView):
    permission_classes = (IsActiveUser, HasRole(Role.FOUNDER, Role.INVESTOR))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="payouts_account",
        summary="The user's payout account",
        description=(
            "Status of the user's payout account and the last four digits of the verified bank account. 404 until "
            "the user has started onboarding. Founders and investors only."
        ),
        responses={200: s.PayoutAccountSerializer, **_error_responses(_PAYOUT_ACCOUNT_ERRORS)},
        examples=[
            OpenApiExample(
                "active",
                value={
                    "status": "active",
                    "bank_last4": "6789",
                    "onboarded_at": "2027-03-01T09:30:00Z",
                    "hold_until": None,
                },
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    def get(self, request: Request) -> Response:
        account = PayoutAccount.objects.filter(user=cast("User", request.user)).first()
        if account is None:
            raise _not_found()
        return Response(s.PayoutAccountSerializer(_payout_account_row(account)).data)


# --- MILE-F05: payout lists ----------------------------------------------------------------------------------------


def _distribution_ids(page: list[Payout]) -> dict[Any, Any]:
    """DIST-F06: allocation id -> distribution id for the distribution payouts of a page, in one query."""
    ids = [p.source_id for p in page if p.source == c.SOURCE_DISTRIBUTION]
    if not ids:
        return {}
    from crowdraise.distributions.models import DistributionAllocation

    return dict(DistributionAllocation.objects.filter(pk__in=ids).values_list("pk", "distribution_id"))


def _payout_row(payout: Payout, distributions: dict[Any, Any]) -> dict[str, Any]:
    release = payout.release
    return {
        "source": payout.source,
        "distribution_id": distributions.get(payout.source_id),
        "id": payout.pk,
        "amount_minor": payout.amount_minor,
        "currency": payout.currency,
        "status": payout.status,
        "waiting_reason": payout.waiting_reason,
        "contract_id": release.contract_id if release is not None else None,
        "milestone_seq": release.milestone.seq if release is not None else None,
        "sent_at": payout.sent_at,
        "paid_at": payout.paid_at,
    }


_PAYOUT_EXAMPLE = {
    "source": "release",
    "distribution_id": None,
    "id": "8e1f2a3b-4c5d-4e6f-8a9b-0c1d2e3f4a5b",
    "amount_minor": 4950000,
    "currency": "USD",
    "status": "sent",
    "waiting_reason": "",
    "contract_id": _CONTRACT,
    "milestone_seq": 1,
    "sent_at": "2027-04-02T10:05:00Z",
    "paid_at": None,
}
_PAGING_PARAMS = [
    OpenApiParameter("cursor", str, description="`next_cursor` from the previous page."),
    OpenApiParameter("limit", int, description="Rows per page, 1 to 100 (default 20)."),
]


class PayoutListView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="payouts_list",
        summary="My payouts",
        description=(
            "The signed-in user's payouts to their bank, newest first. A `pending` payout says in `waiting_reason` "
            "why it waits (for example `no_active_payout_account` until payout onboarding is finished)."
        ),
        parameters=_PAGING_PARAMS,
        responses={200: s.PayoutListSerializer},
        examples=[
            OpenApiExample(
                "one_payout",
                value={"results": [_PAYOUT_EXAMPLE], "next_cursor": None},
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    def get(self, request: Request) -> Response:
        paginator = CursorPagination()
        queryset = Payout.objects.filter(recipient=cast("User", request.user)).select_related("release__milestone")
        page = list(paginator.paginate_queryset(queryset, request, view=self) or [])
        distributions = _distribution_ids(page)
        rows: Any = [_payout_row(p, distributions) for p in page]
        return paginator.get_paginated_response(s.PayoutRowSerializer(rows, many=True).data)


_ADMIN_PAYOUT_ERRORS: dict[str, tuple[str, int, dict[str, Any]]] = {
    "validation_error": ("Some fields are invalid.", 400, {"fields": {"status": ["Unknown status."]}}),
}


class AdminPayoutListView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(c.PAYOUTS_ADMIN_AREA))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="admin_payouts_list",
        summary="Payouts (Admin)",
        description=(
            "All payouts to founders and investors, newest first, optionally only one `status` (`pending`, `sent`, "
            "`paid`, `failed`, "
            "`reversed`). Failed payouts also appear in the money-retry queue. Admins with the payouts permission "
            "(and 2FA)."
        ),
        parameters=[
            OpenApiParameter("status", str, enum=list(c.PAYOUT_STATUSES), description="Only payouts in this status."),
            *_PAGING_PARAMS,
        ],
        responses={200: s.AdminPayoutListSerializer, **_error_responses(_ADMIN_PAYOUT_ERRORS)},
        examples=[
            OpenApiExample(
                "failed",
                value={
                    "results": [
                        {
                            **_PAYOUT_EXAMPLE,
                            "status": "failed",
                            "sent_at": None,
                            "recipient_id": "2a3b4c5d-6e7f-4a8b-9c0d-1e2f3a4b5c6d",
                            "release_id": "5d6e7f8a-9b0c-4d1e-8f2a-3b4c5d6e7f8a",
                            "attempts": 2,
                            "last_error": "provider_error",
                        }
                    ],
                    "next_cursor": None,
                },
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    def get(self, request: Request) -> Response:
        status = request.query_params.get("status") or ""
        if status and status not in c.PAYOUT_STATUSES:
            raise DomainError(
                "validation_error", "Some fields are invalid.", 400, {"fields": {"status": ["Unknown status."]}}
            )
        queryset = Payout.objects.select_related("release__milestone")
        if status:
            queryset = queryset.filter(status=status)
        paginator = CursorPagination()
        page = list(paginator.paginate_queryset(queryset, request, view=self) or [])
        distributions = _distribution_ids(page)
        rows: Any = [
            {
                **_payout_row(p, distributions),
                "recipient_id": p.recipient_id,
                "release_id": p.release_id,
                "attempts": p.attempts,
                "last_error": p.last_error,
            }
            for p in page
        ]
        return paginator.get_paginated_response(s.AdminPayoutRowSerializer(rows, many=True).data)


# --- MILE-F08: contract statement ----------------------------------------------------------------------------------

_STATEMENT_EXAMPLE = {
    "contract_id": _CONTRACT,
    "currency": "USD",
    "status": "ACTIVE",
    "generated_at": "2027-07-15T10:00:00Z",
    "funded_minor": 10000000,
    "held_balance_minor": 5000000,
    "released_gross_minor": 5000000,
    "fees": {"investor_minor": 100000, "founder_minor": 50000, "investor_refunded_minor": 0},
    "paid_out_minor": 4950000,
    "refunded_minor": 0,
    "distributions_minor": 0,
    "entries": {
        "results": [
            {
                "entry_id": "0b7e2c1d-4a5f-4e6b-9c8d-7e6f5a4b3c2d",
                "kind": "payout",
                "created_at": "2027-07-14T09:00:00Z",
                "amount_minor": -4950000,
                "ref_type": "payout",
                "ref_id": "1c8f3d2e-5b6a-4f7c-8d9e-8f7a6b5c4d3e",
                "label": "Payout to founder",
            },
            {
                "entry_id": "2d9a4e3f-6c7b-4a8d-9e0f-9a8b7c6d5e4f",
                "kind": "release",
                "created_at": "2027-07-10T12:00:00Z",
                "amount_minor": -5000000,
                "ref_type": "release",
                "ref_id": "3e0b5f4a-7d8c-4b9e-8f1a-0b9c8d7e6f5a",
                "label": "Milestone 1 release",
            },
            {
                "entry_id": "4f1c6a5b-8e9d-4c0f-9a2b-1c0d9e8f7a6b",
                "kind": "payment_in",
                "created_at": "2027-03-01T08:00:00Z",
                "amount_minor": 10000000,
                "ref_type": "funding_payment",
                "ref_id": "5a2d7b6c-9f0e-4d1a-8b3c-2d1e0f9a8b7c",
                "label": "Investor payment",
            },
        ],
        "next_cursor": None,
    },
    "final": False,
}


class ContractStatementView(APIView):
    permission_classes = [IsActiveUser]
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="contracts_statement",
        summary="Statement of a contract",
        description=(
            "One account of the contract's money in minor units: paid in (net of returned payments), what the held "
            "payment still holds, released, fees, paid out, refunded and distributions. Every number is a sum over "
            "the ledger, and `entries` lists every ledger entry behind it, newest first (cursor-paginated). For a "
            "COMPLETED contract the totals are the figures frozen at completion (`final: true`). The founder sees "
            "the investor fees as null. Founder, investor, or an admin with the contracts or monitoring permission; "
            "others 404."
        ),
        parameters=_PAGING_PARAMS,
        responses={
            200: s.StatementSerializer,
            404: error_response("404 error.", error_example("not_found", "Not found.", {}, "404")),
        },
        examples=[
            OpenApiExample(
                "milestone_1_released_and_paid_out",
                summary="A $100,000.00 contract after milestone 1 ($50,000.00) was released and paid out",
                value=_STATEMENT_EXAMPLE,
                response_only=True,
                status_codes=["200"],
            )
        ],
    )
    def get(self, request: Request, contract_id: str) -> Response:
        user = cast("User", request.user)
        contract = readable_contract(user, contract_id)
        frozen = statements.final_totals(contract) if contract.status == cc.COMPLETED else None
        if frozen is not None:
            data, generated_at = frozen
        else:
            data, generated_at = statements.totals(contract), timezone.now()
        fee_block = dict(data["fees"])
        if user.pk == contract.founder_id:
            fee_block["investor_minor"] = None
            fee_block["investor_refunded_minor"] = None
        paginator = CursorPagination()
        page = list(paginator.paginate_queryset(statements.entries(contract), request, view=self) or [])
        body: dict[str, object] = {
            "contract_id": contract.pk,
            "currency": contract.currency,
            "status": contract.status,
            "generated_at": generated_at,
            **{k: data[k] for k in statements.TOTAL_FIELDS if k != "fees"},
            "fees": fee_block,
            "entries": {
                "results": [statements.entry_row(e) for e in page],
                "next_cursor": paginator._next_cursor(),
            },
            "final": frozen is not None,
        }
        return Response(s.StatementSerializer(body).data)
