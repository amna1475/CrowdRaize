"""The same questions with the real model (`make rag-eval-live`). Costs money; never part of CI."""

import os

import pytest

from tests.rag_eval.runner import Harness, check, load_questions

PROVIDER = os.environ.get("AI_LLM_PROVIDER") or "anthropic"
KEY = f"{PROVIDER.upper()}_API_KEY"
pytestmark = [pytest.mark.live, pytest.mark.skipif(not os.environ.get(KEY), reason=f"{KEY} is not set")]


@pytest.fixture(scope="module")
def live_harness() -> Harness:
    return Harness(live=True)


@pytest.mark.parametrize("question", load_questions(), ids=lambda q: q["id"])
def test_live_question(live_harness: Harness, question: dict[str, object]) -> None:
    result = live_harness.ask(question)
    assert check(result, live=True) == [], result.text
