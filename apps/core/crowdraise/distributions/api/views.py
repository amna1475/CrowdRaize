from datetime import date
from typing import Any, cast
from uuid import UUID

from drf_spectacular.utils import OpenApiExample, OpenApiParameter, PolymorphicProxySerializer, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise.accounts.models import User
from crowdraise.auth.permissions import ADMIN_BASE_PERMISSIONS, HasAdminPermission, IsActiveUser
from crowdraise.auth.serializers import error_example, error_response
from crowdraise.distributions import calculator, challenges, funding, reports, services
from crowdraise.distributions import constants as c
from crowdraise.distributions.api import rows
from crowdraise.distributions.api import serializers as s
from crowdraise.distributions.models import Distribution, PnLReport, ReconciliationRun
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.pagination import CursorPagination
from crowdraise.platform.throttling import GlobalUserThrottle
from crowdraise.startups import services as startups

Errors = dict[str, tuple[str, int, dict[str, Any]]]

_STARTUP = "1b2c3d4e-5f60-4a7b-8c9d-0e1f2a3b4c5d"
_REPORT = "2c3d4e5f-6071-4b8c-9d0e-1f2a3b4c5d6e"
_DISTRIBUTION = "3d4e5f60-7182-4c9d-8e1f-2a3b4c5d6e7f"
_ALLOCATION = "4e5f6071-8293-4d0e-9f2a-3b4c5d6e7f80"
_CONTRACT = "6f1c2a4e-9d3b-4c1a-8e2f-1a2b3c4d5e6f"
_INVESTOR = "5f607182-93a4-4e1f-8a3b-4c5d6e7f8091"

_NOT_FOUND: Errors = {"not_found": ("Not found.", 404, {})}
_PAGING = [
    OpenApiParameter("cursor", str, description="`next_cursor` from the previous page."),
    OpenApiParameter("limit", int, description="Rows per page, 1 to 100 (default 20)."),
]


def _error_responses(errors: Errors) -> dict[int, Any]:
    by_status: dict[int, list[OpenApiExample]] = {}
    for code, (message, status, details) in errors.items():
        by_status.setdefault(status, []).append(error_example(code, message, details, str(status)))
    return {status: error_response(f"{status} error.", *examples) for status, examples in sorted(by_status.items())}


def _example(name: str, value: Any, status: int = 200) -> OpenApiExample:
    return OpenApiExample(name, value=value, response_only=True, status_codes=[str(status)])


def _uuid(value: str) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise reports.not_found() from None


def _user(request: Request) -> User:
    return cast("User", request.user)


class _PeriodPagination(CursorPagination):
    ordering = ("-period_start", "-created_at", "-id")


class _RunPagination(CursorPagination):
    ordering = ("-run_date", "-created_at", "-id")


# --- P&L reports (F01) -----------------------------------------------------------------------------------------------

_REPORT_EXAMPLE = {
    "id": _REPORT,
    "startup_id": _STARTUP,
    "frequency": "quarterly",
    "period_start": "2027-01-01",
    "period_end": "2027-03-31",
    "currency": "USD",
    "revenue_minor": 5000000,
    "expenses_minor": 4000000,
    "net_profit_minor": 1000000,
    "status": "accepted",
    "notes": "",
    "attachment": None,
    "submitted_at": "2027-04-05T09:00:00Z",
    "reported_net_minor": 1000000,
    "flags": [],
    "review_reason": "",
}
_CREATE_ERRORS: Errors = {
    "validation_error": (
        "Some fields are invalid.",
        400,
        {"fields": {"period_end": ["Choose a whole calendar month, quarter or year."]}},
    ),
    "idempotency_key_required": ("Send an Idempotency-Key header.", 400, {}),
    **_NOT_FOUND,
    "no_distribution_contract": (
        "No active contract of this startup asks for a report of this length.",
        409,
        {"frequency": "monthly"},
    ),
    "pnl_period_exists": ("There is already a report for this period.", 409, {}),
    "later_period_computed": (
        "A later period was already worked out, so an earlier one can't be added any more.",
        409,
        {},
    ),
}


class StartupPnLView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="pnl_list",
        summary="P&L reports of a startup",
        description=(
            "Newest period first. The founder sees every report of their startup, with flags and the review reason. An "
            "investor sees accepted reports while they hold a signed contract with the startup that has not ended. "
            "Admins with the payouts permission see all; everyone else gets 404."
        ),
        parameters=_PAGING,
        responses={200: s.PnLListSerializer, **_error_responses(_NOT_FOUND)},
        examples=[_example("one", {"results": [_REPORT_EXAMPLE], "next_cursor": None})],
    )
    def get(self, request: Request, startup_id: str) -> Response:
        user = _user(request)
        found = reports.for_startup(user, _uuid(startup_id)).select_related("startup")
        paginator = _PeriodPagination()
        page = list(paginator.paginate_queryset(found, request, view=self) or [])
        return paginator.get_paginated_response([_report(user, report) for report in page])

    @extend_schema(
        operation_id="pnl_create",
        summary="Send a P&L report",
        description=(
            "The founder reports revenue and expenses for one whole calendar month, quarter or year that has ended. An "
            "active contract must ask for reports of that length. CrowdRaise computes the net result, accepts the "
            "report (unless Admin review is switched on), and works out what each investor is owed. Points that look "
            "odd are flagged and hold the payments until an Admin has looked. Needs an `Idempotency-Key`."
        ),
        request=s.PnLCreateSerializer,
        responses={201: s.PnLReportSerializer, **_error_responses(_CREATE_ERRORS)},
        examples=[_example("accepted", _REPORT_EXAMPLE, 201)],
    )
    @idempotent()
    def post(self, request: Request, startup_id: str) -> Response:
        user = _user(request)
        startup = startups.get_owned(user, _uuid(startup_id))
        body = s.PnLCreateSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        report = reports.submit(startup, user, **cast("dict[str, Any]", body.validated_data))
        return Response(_report(user, report), status=201)


def _report(user: User, report: PnLReport) -> Any:
    investor = report.startup.owner_id != user.pk and not reports.is_payouts_admin(user)
    return s.PnLReportSerializer(rows.report_row(report, investor_view=investor)).data


class PnLDetailView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="pnl_detail",
        summary="One P&L report",
        description="Same access as the list: the founder, investors with a live contract (accepted reports), admins.",
        responses={200: s.PnLReportSerializer, **_error_responses(_NOT_FOUND)},
        examples=[_example("report", _REPORT_EXAMPLE)],
    )
    def get(self, request: Request, report_id: str) -> Response:
        return Response(_report(_user(request), reports.get(_user(request), _uuid(report_id))))


_FORBIDDEN: Errors = {"forbidden_role": ("You don't have the payouts permission.", 403, {})}


class AdminPnLDecisionView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(c.ADMIN_AREA))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="admin_pnl_decision",
        summary="Accept or reject a P&L report (Admin)",
        description=(
            "Only used when `PNL_ADMIN_REVIEW` is on, for a `submitted` report. Accepting works out the distribution. "
            "Rejecting needs a reason of 10 to 2000 characters; the founder may then send the period again. Admins "
            "with the payouts permission (and 2FA). Needs an `Idempotency-Key`."
        ),
        request=s.PnLDecisionSerializer,
        responses={
            200: s.PnLReportSerializer,
            **_error_responses(
                {
                    "validation_error": (
                        "Some fields are invalid.",
                        400,
                        {"fields": {"reason": ["Enter 10 to 2000 characters."]}},
                    ),
                    **_FORBIDDEN,
                    **_NOT_FOUND,
                    "invalid_status_transition": ("This report was already decided.", 409, {"status": "accepted"}),
                }
            ),
        },
        examples=[_example("accepted", _REPORT_EXAMPLE)],
    )
    @idempotent()
    def post(self, request: Request, report_id: str) -> Response:
        body = s.PnLDecisionSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        data = cast("dict[str, Any]", body.validated_data)
        report = reports.decide(
            _uuid(report_id), admin=_user(request), decision=data["decision"], reason=data["reason"]
        )
        return Response(_report(_user(request), report))


# --- calculator (F02) ------------------------------------------------------------------------------------------------


class EquityCalculatorView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="ledger_equity_calculate",
        summary="Equity and distribution calculator",
        description=(
            "Works out a priced round, a SAFE conversion, a cap table or a profit distribution with every value in "
            'between. Nothing is stored. Money is whole cents; percentages, prices and shares are text (`"12.5"`). '
            "Prices come back with 10 decimals, percentages with 6, rounded half up. A SAFE with a valuation cap needs "
            "`pre_money_shares`; when given, `next_round_price` must match the pre-money valuation divided by it."
        ),
        parameters=[OpenApiParameter("mode", str, OpenApiParameter.PATH, enum=list(s.CALCULATOR_MODES))],
        request=PolymorphicProxySerializer(
            component_name="EquityCalculatorRequest",
            serializers=[row[0] for row in s.CALCULATOR_MODES.values()],
            resource_type_field_name=None,
        ),
        responses={
            200: PolymorphicProxySerializer(
                component_name="EquityCalculatorResult",
                serializers=[row[2] for row in s.CALCULATOR_MODES.values()],
                resource_type_field_name=None,
            ),
            **_error_responses(
                {
                    "validation_error": (
                        "Some fields are invalid.",
                        400,
                        {"fields": {"holders": ["The percentages add up to more than 100."]}},
                    ),
                    **_NOT_FOUND,
                }
            ),
        },
        examples=[
            OpenApiExample(
                "priced_round",
                value={
                    "pre_money_valuation": 400000000,
                    "investment_amount": 100000000,
                    "shares_outstanding": "1000000",
                },
                request_only=True,
            )
        ],
    )
    def post(self, request: Request, mode: str) -> Response:
        if mode not in s.CALCULATOR_MODES:
            raise reports.not_found()
        serializer, compute, _ = s.CALCULATOR_MODES[mode]
        body = serializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            return Response(compute(body.validated_data))
        except calculator.CalculatorError as exc:
            raise reports.invalid(exc.field, exc.message) from None


# --- distributions (F03 to F05) --------------------------------------------------------------------------------------

_ROW_EXAMPLE = {
    "id": _DISTRIBUTION,
    "startup_id": _STARTUP,
    "startup_name": "Acme Robotics",
    "pnl_report_id": _REPORT,
    "frequency": "quarterly",
    "period_start": "2027-01-01",
    "period_end": "2027-03-31",
    "currency": "USD",
    "status": "computed",
    "created_at": "2027-04-05T09:00:01Z",
    "completed_at": None,
    "viewer_role": "founder",
    "distributable_minor": 50000,
    "my_amount_minor": None,
}
_DETAIL_EXAMPLE = {
    **_ROW_EXAMPLE,
    "challenge_ends_at": "2027-04-19T09:00:01Z",
    "approved_at": None,
    "funded_at": None,
    "payment": None,
    "workings": {
        "formula": c.FORMULA_VERSION,
        "revenue_minor": 5000000,
        "net_profit_minor": 1000000,
        "carry_before_minor": 0,
        "carry_after_minor": 0,
        "profit_after_losses_minor": 1000000,
    },
    "allocations": [
        {
            "id": _ALLOCATION,
            "contract_id": _CONTRACT,
            "investor_id": _INVESTOR,
            "investor_name": "Sam Investor",
            "instrument": "equity",
            "share_pct": "10.00",
            "ratio_pct": "50.00",
            "amount_minor": 50000,
            "status": "pending",
            "waiting_reason": "",
            "sent_at": None,
            "can_challenge": False,
            "holds": [],
        }
    ],
    "refunds": [],
}
_FUNDING_EXAMPLE = {
    **_DETAIL_EXAMPLE,
    "status": "funding",
    "approved_at": "2027-04-06T10:00:00Z",
    "payment": {
        "processing_cost_minor": 400,
        "total_due_minor": 50400,
        "url": "https://checkout.example.com/pay/pr_1",
        "expires_at": "2027-04-09T10:00:00Z",
        "processing": False,
        "failure": "",
    },
}


def _detail(user: User, distribution: Distribution) -> Response:
    return Response(s.DistributionDetailSerializer(rows.distribution_detail(user, distribution)).data)


class DistributionListView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="distributions_list",
        summary="My distributions",
        description=(
            "Newest first. A founder sees the distributions of their startups with the total; an investor those that "
            "pay them, with only their own amount. Admins with the payouts permission see all."
        ),
        parameters=[
            OpenApiParameter("startup_id", UUID, description="Only this startup."),
            OpenApiParameter("role", str, enum=["founder", "investor"], description="Only one side."),
            *_PAGING,
        ],
        responses={
            200: s.DistributionListSerializer,
            **_error_responses(
                {"validation_error": ("Some fields are invalid.", 400, {"fields": {"role": ["Unknown role."]}})}
            ),
        },
        examples=[_example("one", {"results": [_ROW_EXAMPLE], "next_cursor": None})],
    )
    def get(self, request: Request) -> Response:
        user = _user(request)
        role = request.query_params.get("role") or None
        if role not in (None, "founder", "investor"):
            raise reports.invalid("role", "Unknown role.")
        found = services.visible_to(user, role).select_related("startup", "pnl_report")
        startup_id = request.query_params.get("startup_id")
        if startup_id:
            try:
                found = found.filter(startup_id=UUID(startup_id))
            except ValueError:
                raise reports.invalid("startup_id", "Unknown startup.") from None
        paginator = CursorPagination()
        page = list(paginator.paginate_queryset(found, request, view=self) or [])
        data: Any = rows.distribution_rows(user, page)
        return paginator.get_paginated_response(s.DistributionRowSerializer(data, many=True).data)


class DistributionDetailView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="distributions_detail",
        summary="One distribution",
        description=(
            "The founder and admins with the payouts permission see the workings, every investor's payment and the "
            "founder's own payment. An investor sees the header and only their own payments. Everyone else gets 404."
        ),
        responses={200: s.DistributionDetailSerializer, **_error_responses(_NOT_FOUND)},
        examples=[_example("founder", _DETAIL_EXAMPLE)],
    )
    def get(self, request: Request, distribution_id: str) -> Response:
        user = _user(request)
        return _detail(user, services.get(user, _uuid(distribution_id)))


_CHALLENGE_ERRORS: Errors = {
    "validation_error": (
        "Some fields are invalid.",
        400,
        {"fields": {"reason": ["Enter 20 to 2000 characters."]}},
    ),
    **_NOT_FOUND,
    "challenge_window_closed": (
        "The time to question this payment is over.",
        409,
        {"window_ends_at": "2027-04-19T09:00:01Z"},
    ),
    "allocation_not_challengeable": ("This payment was already sent or closed.", 409, {"status": "sent"}),
    "already_challenged": ("You already questioned this payment.", 409, {}),
}


class AllocationChallengeView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="distribution_allocation_challenge",
        summary="Question my payment",
        description=(
            "An investor asks for a check of their own payment, within 14 days after it was worked out and before it "
            "is sent. The payment is held until an Admin decides; the other investors are paid on time. For a formal "
            "dispute use `POST /disputes` with subject `payout`. Needs an `Idempotency-Key`."
        ),
        request=s.ChallengeSerializer,
        responses={200: s.DistributionDetailSerializer, **_error_responses(_CHALLENGE_ERRORS)},
        examples=[_example("held", {**_DETAIL_EXAMPLE, "viewer_role": "investor"})],
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str, allocation_id: str) -> Response:
        body = s.ChallengeSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        user, pk = _user(request), _uuid(distribution_id)
        reason = str(cast("dict[str, Any]", body.validated_data)["reason"])
        challenges.challenge(user, pk, _uuid(allocation_id), reason=reason)
        return _detail(user, services.get(user, pk))


_FUNDING_ERRORS: Errors = {
    "forbidden_role": ("Only the founder can do this.", 403, {}),
    **_NOT_FOUND,
    "invalid_status_transition": (
        "This is not possible while the distribution is completed.",
        409,
        {"status": "completed"},
    ),
    "held_payments_disabled": ("Payments aren't switched on yet.", 409, {}),
}


class DistributionApproveView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="distribution_approve",
        summary="Approve a distribution",
        description=(
            "The founder confirms the amounts and gets a link to pay the total by bank debit, plus the bank's "
            "processing cost. If the payment provider is down the distribution stays `approved`; ask for the link "
            "again with `funding-link`. Needs an `Idempotency-Key`."
        ),
        request=None,
        responses={200: s.DistributionDetailSerializer, **_error_responses(_FUNDING_ERRORS)},
        examples=[_example("funding", _FUNDING_EXAMPLE)],
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str) -> Response:
        user, pk = _user(request), _uuid(distribution_id)
        funding.approve(user, pk)
        return _detail(user, services.get(user, pk))


class DistributionFundingLinkView(APIView):
    permission_classes = (IsActiveUser,)
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="distribution_funding_link",
        summary="Get the payment link again",
        description=(
            "Returns the open payment link of an approved distribution, or a new one when it expired, failed or was "
            "returned by the bank. Needs an `Idempotency-Key`."
        ),
        request=None,
        responses={
            200: s.DistributionDetailSerializer,
            **_error_responses(
                {
                    **_FUNDING_ERRORS,
                    "payment_processing": ("Your payment is being processed.", 409, {}),
                    "provider_unavailable": (
                        "Payments is temporarily unavailable. Please try again shortly.",
                        503,
                        {"provider": "payments", "retry_after": 30},
                    ),
                }
            ),
        },
        examples=[_example("funding", _FUNDING_EXAMPLE)],
    )
    @idempotent()
    def post(self, request: Request, distribution_id: str) -> Response:
        user, pk = _user(request), _uuid(distribution_id)
        funding.funding_link(user, pk)
        return _detail(user, services.get(user, pk))


# --- reconciliation (F07) --------------------------------------------------------------------------------------------


class AdminReconciliationView(APIView):
    permission_classes = (*ADMIN_BASE_PERMISSIONS, HasAdminPermission(c.RECONCILE_AREA))
    throttle_classes = (GlobalUserThrottle,)

    @extend_schema(
        operation_id="admin_reconciliation_list",
        summary="Reconciliation runs (Admin)",
        description=(
            "Every comparison of the ledger with the payment provider's balances, newest first. Admins with the "
            "monitoring permission (and 2FA)."
        ),
        parameters=[OpenApiParameter("date", date, description="Only runs of this day."), *_PAGING],
        responses={
            200: s.ReconciliationListSerializer,
            **_error_responses(
                {
                    "validation_error": (
                        "Some fields are invalid.",
                        400,
                        {"fields": {"date": ["Use the form YYYY-MM-DD."]}},
                    ),
                    "forbidden_role": ("You don't have the monitoring permission.", 403, {}),
                }
            ),
        },
        examples=[
            _example(
                "mismatch",
                {
                    "results": [
                        {
                            "id": "60718293-a4b5-4f2a-9b4c-5d6e7f8091a2",
                            "run_date": "2027-04-06",
                            "trigger": "beat",
                            "status": "mismatches",
                            "checked": 12,
                            "skipped": 0,
                            "mismatches": [{"account": "platform:USD", "ledger_minor": 50000, "provider_minor": 49999}],
                            "finished_at": "2027-04-06T02:00:03Z",
                        }
                    ],
                    "next_cursor": None,
                },
            )
        ],
    )
    def get(self, request: Request) -> Response:
        found = ReconciliationRun.objects.all()
        day = request.query_params.get("date")
        if day:
            try:
                found = found.filter(run_date=date.fromisoformat(day))
            except ValueError:
                raise reports.invalid("date", "Use the form YYYY-MM-DD.") from None
        paginator = _RunPagination()
        page = list(paginator.paginate_queryset(found, request, view=self) or [])
        return paginator.get_paginated_response([_run(row) for row in page])


def _run(row: ReconciliationRun) -> dict[str, Any]:
    fields = ("id", "run_date", "trigger", "status", "checked", "skipped", "mismatches", "finished_at")
    return {name: getattr(row, name) for name in fields}
