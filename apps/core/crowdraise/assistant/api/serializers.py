from typing import Any

from rest_framework import serializers

from crowdraise.assistant.models import AssistantMessage


class AskSerializer(serializers.Serializer[Any]):
    question = serializers.CharField(max_length=1000)
    startup_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class MessageSerializer(serializers.ModelSerializer[AssistantMessage]):
    class Meta:
        model = AssistantMessage
        fields = (
            "id",
            "role",
            "content",
            "intent",
            "tool_calls",
            "sources",
            "freshness_note",
            "refused",
            "advice_refused",
            "truncated",
            "ai_generated",
            "ai_model",
            "ai_prompt_version",
            "created_at",
        )
