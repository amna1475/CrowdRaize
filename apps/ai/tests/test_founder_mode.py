"""ADVS-F05: founder questions with a real-world check (ADVS-T105..T114)."""

import json
from typing import Any

import pytest
from structlog.testing import capture_logs

from app.errors import ApiError
from app.gateway.prompting import estimate_tokens
from app.graphs.advisory import NONE_ANSWER
from app.providers.fake_llm import FakeLLM
from tests.advs import QUESTION, WEB, Answer, Rag, answer_calls, user_prompt

GENERIC = "invoicing software prices United States"


def ask(rag: Rag, category: str, query: str = GENERIC, **over: Any) -> Answer:
    FakeLLM.script("advisory_classify", [{"category": category, "search_query": query}])
    return rag.ask(mode="founder_advisor", **over)


@pytest.mark.parametrize("category", ["market", "competitor"])
def test_advs_t105_t106_the_web_is_searched_next_to_confident_documents(rag: Rag, category: str) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    rag.script_web()
    answer = ask(rag, category)
    assert len(rag.web.calls) == 1
    assert (answer.meta["route"], answer.meta["confidence"]) == ("kb", 0.95)
    assert [c["type"] for c in answer.meta["citations"]] == ["chunk", "web", "web"]
    assert '<data source="chunk.1">' in user_prompt() and '<data source="web.2">' in user_prompt()
    assert "never present web figures as the startup's own" in answer_calls()[0]["system"]


def test_advs_t107_low_confidence_merges_the_good_chunks(rag: Rag) -> None:
    rag.seed(("Related.", 0.65), ("Unrelated.", 0.5))
    rag.script_web()
    answer = ask(rag, "market")
    assert answer.meta["route"] == "web"
    assert answer.meta["confidence"] == pytest.approx(0.7 * 0.65 + 0.3 * 0.575, abs=0.001)
    assert [c["ref"] for c in answer.meta["citations"]] == ["context#0", WEB[0].url, WEB[1].url]
    assert len(rag.web.calls) == 1


def test_advs_t108_nothing_found(rag: Rag) -> None:
    rag.seed(("Related.", 0.65))
    answer = ask(rag, "market")
    assert (answer.text, answer.meta["route"], answer.meta["citations"]) == (NONE_ANSWER, "none", [])


@pytest.mark.parametrize("category", ["product", "finance", "other"])
def test_advs_t109_other_categories_only_fall_back_to_the_web(rag: Rag, category: str) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    rag.script_web()
    assert ask(rag, category, "").meta["route"] == "kb"
    assert rag.web.calls == []
    assert ask(rag, category, "", question="rainfall in Peru last year").meta["route"] == "web"
    assert len(rag.web.calls) == 1


@pytest.mark.parametrize("failure", ["invalid output", "unavailable"])
def test_advs_t110_a_failed_classifier_does_not_fail_the_answer(rag: Rag, failure: str) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    rag.script_web()
    scripts: dict[str, list[Any]] = {"invalid output": ["nonsense", "nonsense"], "unavailable": [RuntimeError("down")]}
    FakeLLM.script("advisory_classify", scripts[failure])
    FakeLLM.script("advisory_answer", ["It costs 40 dollars [1]."])
    with capture_logs() as logs:
        answer = rag.ask(mode="founder_advisor")
    assert answer.text == "It costs 40 dollars [1]."
    assert answer.meta["classification"] == {"category": "other", "fallback": True}
    code = "ai_invalid_output" if failure == "invalid output" else "ai_unavailable"
    failed = [line for line in logs if line["event"] == "rag.classify_failed"]
    assert failed == [{"event": "rag.classify_failed", "log_level": "warning", "error_code": code}]
    assert rag.web.calls == []


def test_advs_t110_open_breaker(rag: Rag) -> None:
    """The answer uses the same model breaker, so what can still be delivered is the fixed text."""
    rag.app.state.gateway.runner.breaker.open()
    answer = rag.ask(mode="founder_advisor")
    assert answer.meta["classification"] == {"category": "other", "fallback": True}
    assert answer.text == NONE_ANSWER and FakeLLM.calls == []


def test_advs_t110_a_broken_classifier_does_not_block_answers_for_everybody(rag: Rag) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    for _ in range(8):
        FakeLLM.script("advisory_classify", [ApiError("ai_unavailable", "down", 503)])
        assert rag.ask(mode="founder_advisor").meta["route"] == "kb"


def test_advs_t111_the_web_query_is_generic(rag: Rag) -> None:
    rag.seed(("Acme costs 40 dollars and has 7 customers.", 0.95))
    rag.script_web()
    ask(rag, "market", f"ACME {GENERIC} acme")
    assert rag.web.calls == [(GENERIC, 5)]


def test_advs_t111_without_a_query_the_question_is_used_without_the_name(rag: Rag) -> None:
    ask(rag, "competitor", "", question="Who competes with Acme? " + "word " * 60)
    query = rag.web.calls[0][0]
    assert query.startswith("Who competes with ? word") and "acme" not in query.lower() and len(query) <= 200


def test_advs_t111_investor_questions_only_search_as_a_fallback(rag: Rag) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    rag.ask()
    assert rag.web.calls == []
    rag.ask(question="rainfall in Peru last year")
    assert rag.web.calls == [("rainfall in Peru last year", 5)]
    assert [c["task"] for c in FakeLLM.calls] == ["advisory_answer"]


def test_advs_t112_classification_is_reported_without_the_query(rag: Rag) -> None:
    rag.script_web()
    answer = ask(rag, "market")
    assert answer.meta["classification"] == {"category": "market", "fallback": False}
    assert GENERIC not in json.dumps(answer.events)
    for mode in ("investor_dd", "mentor"):
        assert "classification" not in rag.ask(mode=mode).meta


def test_advs_t113_usage_is_the_sum_of_both_calls(rag: Rag) -> None:
    def used(call: dict[str, Any]) -> int:
        return estimate_tokens(f"{call['system']}\n{call['messages'][0]['content']}")

    rag.seed(("Acme costs 40 dollars.", 0.95))
    FakeLLM.script("advisory_answer", ["Forty [1]."])
    answer = ask(rag, "product", "")
    classify, reply = FakeLLM.calls
    classified = estimate_tokens(json.dumps({"category": "product", "search_query": ""}))
    assert answer.done["usage"] == {
        "input_tokens": used(classify) + used(reply),
        "output_tokens": classified + estimate_tokens("Forty [1]."),
    }
    assert answer.done["model"] == reply["model"]

    FakeLLM.calls.clear()
    nothing = ask(rag, "product", "", question="rainfall in Peru last year")
    assert nothing.done["model"] is None
    assert nothing.done["usage"] == {"input_tokens": used(FakeLLM.calls[0]), "output_tokens": classified}


def test_advs_t114_the_knowledge_base_is_cited_by_title(rag: Rag) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    assert ask(rag, "product", "").meta["route"] == "kb"  # no kb_global collection yet
    rag.seed(("Price on value.", 0.97), collection="kb_global")
    cited = ask(rag, "product", "", question=QUESTION).meta["citations"]
    assert (cited[0]["title"], cited[0]["ref"]) == ("Pricing guide", "kb_doc:pricing-guide#0")
