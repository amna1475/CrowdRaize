from django.conf import settings
from django.urls import URLPattern, URLResolver, include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.permissions import AllowAny

from crowdraise.advisory.urls import urlpatterns as advisory_api
from crowdraise.assistant.api.urls import internal_urlpatterns as assistant_internal
from crowdraise.assistant.api.urls import urlpatterns as assistant_api
from crowdraise.audit.urls import urlpatterns as audit_api
from crowdraise.auth.urls import urlpatterns as auth_api
from crowdraise.contracts.api.urls import urlpatterns as contracts_api
from crowdraise.dashboards.api.urls import urlpatterns as dashboards_api
from crowdraise.deals.api.urls import internal_urlpatterns as deals_internal
from crowdraise.deals.api.urls import urlpatterns as deals_api
from crowdraise.disputes.api.urls import urlpatterns as disputes_api
from crowdraise.distributions.api.urls import urlpatterns as distributions_api
from crowdraise.files.urls import urlpatterns as files_api
from crowdraise.funding.api.urls import urlpatterns as funding_api
from crowdraise.integrations.api.urls import internal_urlpatterns as integrations_internal
from crowdraise.integrations.api.urls import urlpatterns as integrations_api
from crowdraise.jobs.urls import urlpatterns as jobs_api
from crowdraise.legal import fake_esign
from crowdraise.legal.api import urlpatterns as legal_api
from crowdraise.marketplace.api.urls import urlpatterns as marketplace_api
from crowdraise.matching.api.urls import urlpatterns as matching_api
from crowdraise.mentor.api.urls import urlpatterns as mentor_api
from crowdraise.milestones.api.urls import urlpatterns as milestones_api
from crowdraise.notifications.urls import urlpatterns as notifications_api
from crowdraise.onboarding.api.urls import urlpatterns as onboarding_api
from crowdraise.payments.api.urls import urlpatterns as payments_dev_api
from crowdraise.platform import views as platform_views
from crowdraise.platform.urls import api_urlpatterns as platform_api
from crowdraise.platform.urls import health_urlpatterns, internal_urlpatterns
from crowdraise.poc.api.urls import urlpatterns as poc_api
from crowdraise.startups.urls import urlpatterns as startups_api

api_v1: list[URLPattern | URLResolver] = [
    *platform_api,
    *audit_api,
    *auth_api,
    *jobs_api,
    *files_api,
    *notifications_api,
    *onboarding_api,
    *matching_api,
    *startups_api,
    *advisory_api,
    *mentor_api,
    *assistant_api,
    *poc_api,
    *deals_api,
    *funding_api,
    *milestones_api,
    *distributions_api,
    *marketplace_api,
    *contracts_api,
    *legal_api,
    *disputes_api,
    *dashboards_api,
    *payments_dev_api,
    *integrations_api,
    path("schema", SpectacularAPIView.as_view(authentication_classes=[], permission_classes=[AllowAny]), name="schema"),
]
if settings.DEBUG:
    api_v1.append(
        path(
            "schema/docs",
            SpectacularSwaggerView.as_view(url_name="schema", authentication_classes=[], permission_classes=[AllowAny]),
            name="schema-docs",
        )
    )

urlpatterns: list[URLPattern | URLResolver] = [
    *health_urlpatterns,
    path("api/v1/", include(api_v1)),
    path("internal/", include([*internal_urlpatterns, *deals_internal, *integrations_internal, *assistant_internal])),
    *([path("dev/fake-esign/<str:token>", fake_esign.signing_page)] if fake_esign.enabled() else []),
    # Must stay last: unknown /api/ paths get the JSON 404 envelope.
    re_path(r"^api/", platform_views.api_not_found),
]

handler404 = "crowdraise.platform.views.handler404"
handler500 = "crowdraise.platform.views.handler500"
