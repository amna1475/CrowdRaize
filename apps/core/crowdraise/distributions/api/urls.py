from django.urls import path

from crowdraise.distributions.api import views

_DISTRIBUTION = "distributions/<str:distribution_id>"

urlpatterns = [
    path("startups/<str:startup_id>/pnl", views.StartupPnLView.as_view(), name="startup-pnl"),
    path("pnl/<str:report_id>", views.PnLDetailView.as_view(), name="pnl-detail"),
    path("admin/pnl/<str:report_id>/decision", views.AdminPnLDecisionView.as_view(), name="admin-pnl-decision"),
    path("ledger/equity/<str:mode>", views.EquityCalculatorView.as_view(), name="ledger-equity"),
    path("distributions", views.DistributionListView.as_view(), name="distributions-list"),
    path(_DISTRIBUTION, views.DistributionDetailView.as_view(), name="distributions-detail"),
    path(f"{_DISTRIBUTION}/approve", views.DistributionApproveView.as_view(), name="distribution-approve"),
    path(
        f"{_DISTRIBUTION}/funding-link", views.DistributionFundingLinkView.as_view(), name="distribution-funding-link"
    ),
    path(
        f"{_DISTRIBUTION}/allocations/<str:allocation_id>/challenge",
        views.AllocationChallengeView.as_view(),
        name="distribution-allocation-challenge",
    ),
    path("admin/reconciliation", views.AdminReconciliationView.as_view(), name="admin-reconciliation"),
]
