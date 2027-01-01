from django.urls import path

from crowdraise.funding.api import admin, views

urlpatterns = [
    path("admin/monitoring/money-retries", admin.AdminMoneyRetryListView.as_view(), name="admin-money-retries"),
    path(
        "admin/monitoring/money-retries/<str:request_id>/confirm",
        admin.AdminMoneyRetryConfirmView.as_view(),
        name="admin-money-retry-confirm",
    ),
    path("contracts/<str:contract_id>/held-payment", views.HeldPaymentView.as_view(), name="contract-held-payment"),
    path("contracts/<str:contract_id>/phases", views.PhaseListView.as_view(), name="contract-phases"),
    path("contracts/<str:contract_id>/fees", views.FeeBreakdownView.as_view(), name="contract-fees"),
    path("contracts/<str:contract_id>/refunds", views.RefundListView.as_view(), name="contract-refunds"),
    path(
        "contracts/<str:contract_id>/phases/<str:seq>/funding-instructions",
        views.FundingInstructionsView.as_view(),
        name="contract-phase-funding-instructions",
    ),
]
