from django.urls import path

from crowdraise.assistant.api import views

urlpatterns = [
    path("assistant/ask", views.AskView.as_view(), name="assistant-ask"),
    path("assistant/history", views.HistoryView.as_view(), name="assistant-history"),
]

internal_urlpatterns = [
    path("assistant/portfolio", views.PortfolioView.as_view(), name="assistant-portfolio"),
    path("assistant/tools/<str:tool>", views.ToolView.as_view(), name="assistant-tool"),
]
