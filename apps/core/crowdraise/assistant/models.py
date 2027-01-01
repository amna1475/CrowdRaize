"""Assistant threads and messages (ASST-F03). Only completed exchanges are stored; each answer keeps its call log."""

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models import Q

from crowdraise.platform.models import BaseModel


class AssistantThread(BaseModel):
    """One per investor and startup, plus one for the investor's whole portfolio (ASST-A12)."""

    class Scope(models.TextChoices):
        STARTUP = "startup"
        PORTFOLIO = "portfolio"

    investor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="assistant_threads")
    scope = models.CharField(max_length=10, choices=Scope.choices)
    startup = models.ForeignKey(
        "startups.Startup", on_delete=models.CASCADE, null=True, blank=True, related_name="assistant_threads"
    )

    class Meta(BaseModel.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["investor", "startup"],
                condition=Q(startup__isnull=False),
                name="assistant_one_thread_per_startup",
            ),
            models.UniqueConstraint(
                fields=["investor"], condition=Q(startup__isnull=True), name="assistant_one_portfolio_thread"
            ),
        ]


class AssistantMessage(BaseModel):
    class Role(models.TextChoices):
        USER = "user"
        ASSISTANT = "assistant"

    thread = models.ForeignKey(AssistantThread, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=10, choices=Role.choices)
    content = models.TextField()
    intent = models.JSONField(default=list, blank=True)
    tool_calls = models.JSONField(default=list, blank=True)  # [{tool, startup_id, args, ts, ok, reason, duration_ms}]
    sources = models.JSONField(default=list, blank=True)  # [{tool, startup_id, fetched_at, ref}]
    freshness_note = models.CharField(max_length=300, blank=True)
    refused = models.BooleanField(default=False)
    advice_refused = models.BooleanField(default=False)
    truncated = models.BooleanField(default=False)
    ai_generated = models.BooleanField(default=False)
    ai_model = models.CharField(max_length=80, blank=True)
    ai_prompt_version = models.CharField(max_length=80, blank=True)

    class Meta(BaseModel.Meta):
        indexes: ClassVar[list[models.Index]] = [models.Index(fields=["thread", "-created_at"])]
