"""ADVS-F05: the founder question classifier (ADVS-T103, T104)."""

import json
from typing import Any

import jsonschema
import pytest

from app.providers.fake_llm import FakeLLM
from tests.advs import QUESTION, Rag


def test_advs_t103_task_and_schema(rag: Rag) -> None:
    registry = rag.app.state.gateway.registry
    task = registry.task("advisory_classify")
    assert (task.tier, task.advisory_scope) == ("classify", None)
    schema = registry.schema("ai/advisory_classify.v1")
    validator = jsonschema.Draft202012Validator(schema)

    def valid(value: Any) -> bool:
        return bool(validator.is_valid(value))

    for category in ("market", "competitor", "product", "finance", "other"):
        assert valid({"category": category, "search_query": "a"})
    assert valid({"category": "market", "search_query": "a" * 200})
    assert not valid({"category": "market", "search_query": "a" * 201})
    assert not valid({"category": "weather", "search_query": ""})
    assert not valid({"category": "market"})
    assert schema["examples"][0] == {"category": "other", "search_query": ""}


def test_advs_t104_prompt(rag: Rag) -> None:
    rag.ask(mode="founder_advisor", industry="agritech")
    call = next(c for c in FakeLLM.calls if c["task"] == "advisory_classify")
    assert QUESTION not in call["system"]
    assert call["messages"] == [{"role": "human", "content": f'<data source="question">{QUESTION}</data>'}]
    assert 'industry is "agritech"' in call["system"]
    assert "must not contain the startup's name, any person's name, or any figure" in call["system"]
    assert json.dumps(rag.app.state.gateway.registry.schema("ai/advisory_classify.v1")) in call["system"]


@pytest.mark.parametrize("mode", ["investor_dd", "mentor"])
def test_advs_t104_only_founder_questions_are_classified(rag: Rag, mode: str) -> None:
    rag.ask(mode=mode)
    assert [c for c in FakeLLM.calls if c["task"] == "advisory_classify"] == []
