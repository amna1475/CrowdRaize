from django.urls import path

from crowdraise.distributions.api import admin_holds, distributions, equity, reconciliation, views

urlpatterns = [
    path(
        "distributions/<str:distribution_id>/approve",
        distributions.ApproveView.as_view(),
        name="distribution-approve",
    ),
    path(
        "distributions/<str:distribution_id>/funding-link",
        distributions.FundingLinkView.as_view(),
        name="distribution-funding-link",
    ),
    path(
        "distributions/<str:distribution_id>/allocations/<str:allocation_id>/challenge",
        distributions.ChallengeView.as_view(),
        name="distribution-challenge",
    ),
    path("distributions", distributions.DistributionListView.as_view(), name="distributions"),
    path(
        "distributions/<str:distribution_id>",
        distributions.DistributionDetailView.as_view(),
        name="distribution-detail",
    ),
    path("ledger/equity/<str:mode>", equity.EquityCalculatorView.as_view(), name="ledger-equity"),
    path("startups/<str:startup_id>/pnl", views.StartupPnLView.as_view(), name="startup-pnl"),
    path("pnl/<str:report_id>", views.PnLDetailView.as_view(), name="pnl-detail"),
    path("admin/pnl/<str:report_id>/decision", views.AdminPnLDecisionView.as_view(), name="admin-pnl-decision"),
    path("admin/payout-holds", admin_holds.AdminPayoutHoldListView.as_view(), name="admin-payout-holds"),
    path(
        "admin/payout-holds/<str:hold_id>/approve",
        admin_holds.AdminPayoutHoldApproveView.as_view(),
        name="admin-payout-hold-approve",
    ),
    path(
        "admin/payout-holds/<str:hold_id>/correct",
        admin_holds.AdminPayoutHoldCorrectView.as_view(),
        name="admin-payout-hold-correct",
    ),
    path("admin/reconciliation", reconciliation.AdminReconciliationView.as_view(), name="admin-reconciliation"),
]
