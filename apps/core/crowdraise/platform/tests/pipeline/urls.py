"""URL conf for the pipeline tests: the platform test views plus a money-like endpoint with real side effects."""

from django.db import transaction
from django.urls import URLPattern, URLResolver, path
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from crowdraise import events
from crowdraise.audit import services as audit
from crowdraise.platform.idempotency import idempotent
from crowdraise.platform.tests import urls as platform_test_urls


class MoneyMoveView(APIView):
    """Writes an audit entry and a domain event in one transaction, behind `@idempotent`."""

    permission_classes = (AllowAny,)

    @idempotent()
    def post(self, request: Request) -> Response:
        amount = int(dict(request.data)["amount_minor"])
        with transaction.atomic():
            entry = audit.record(
                actor=request.user, action="pipeline.money_moved", target_type="transfer", target_id="t1",
                data={"amount_minor": amount},
            )  # fmt: skip
            events.emit("pipeline.money_moved", {"amount_minor": amount})
        return Response({"seq": entry.seq}, status=201)


urlpatterns: list[URLPattern | URLResolver] = [
    path("api/v1/test/money", MoneyMoveView.as_view()),  # first: the platform list ends with an /api/ catch-all
    *platform_test_urls.urlpatterns,
]
