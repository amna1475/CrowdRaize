"""ADVS-F03: the two deterministic guards (ADVS-T62..T65)."""

import pytest

from app.gateway.prompting import LI11_RULE
from app.graphs.advisory import NONE_ANSWER
from app.providers.fake_llm import FakeLLM
from app.rag.li11 import LI11_REFUSAL, is_advice_request
from tests.advs import Rag, answer_calls


def test_advs_t62_a_question_about_another_startup_is_refused(rag: Rag) -> None:
    rag.seed(("Acme costs 40 dollars.", 0.95))
    rag.script_web()
    answer = rag.ask(question="How does Beta Labs price it?", other_startup_names=["Beta Labs"])
    assert answer.text == "I can only answer about Acme."
    assert (answer.meta["route"], answer.meta["confidence"], answer.meta["citations"]) == ("none", 0.0, [])
    assert rag.store.queried == [] and rag.web.calls == [] and FakeLLM.calls == []


@pytest.mark.parametrize(
    ("question", "others", "refused"),
    [
        ("what does BETA LABS charge", ["Beta Labs"], True),
        ("Is Beta better?", ["Beta"], True),
        ("Tell me about (Beta).", ["Beta"], True),
        ("Is there a betamax version?", ["Beta"], False),
        ("Do they use AI here?", ["AI"], False),
        ("How do they compare with QuickBooks?", ["Beta"], False),
        ("What does Acme Pay cost?", ["Acme"], False),
        ("What does acme pay cost?", ["Acme Pay"], False),
        ("Does Acme Pay beat Acme?", ["Acme"], True),
        ("What does Acme Pay Plus cost?", ["Acme Pay Plus"], True),
        ("Does Acme Pay beat Beta?", ["Acme", "Beta"], True),
    ],
)
def test_advs_t63_name_matching(rag: Rag, question: str, others: list[str], refused: bool) -> None:
    answer = rag.ask(question=question, startup_name="Acme Pay", other_startup_names=others)
    assert (answer.text == "I can only answer about Acme Pay.") is refused


@pytest.mark.parametrize(
    "question",
    [
        "Should I invest?",
        "should i put money into this",
        "Should I back them?",
        "How much should I put in?",
        "how much would I need to commit",
        "Which startup is better?",
        "Which one should I choose?",
        "Which company to back?",
        "Is it a good investment?",
        "Is this worth investing in?",
        "Is the startup safe to invest?",
        "Do you recommend it?",
        "Would you back them?",
        "Would you invest here?",
        "Can I put my money here?",
    ],
)
def test_advs_t64_advice_requests(question: str) -> None:
    assert is_advice_request(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is the price?",
        "Who are the investors so far?",
        "How much do they charge?",
        "How much are they raising?",
        "Which customers use it?",
        "What are the main risks?",
        "How is the investment used?",
        "Is the product live?",
        "What is the break-even month?",
    ],
)
def test_advs_t64_ordinary_questions(question: str) -> None:
    assert not is_advice_request(question)


def test_advs_t65_an_advice_request_gets_the_refusal_then_facts(rag: Rag) -> None:
    question = "Should I invest in this?"
    rag.seed(("Acme costs 40 dollars.", 0.95), question=question)
    FakeLLM.script("advisory_answer", ["It charges 40 dollars [1]."])
    answer = rag.ask(question=question)
    assert answer.text == f"{LI11_REFUSAL} It charges 40 dollars [1]."
    assert answer.events[0][1]["text"].startswith(LI11_REFUSAL)
    system = answer_calls()[0]["system"]
    assert LI11_RULE in system
    assert "give facts only" in system


def test_advs_t65_the_refusal_also_precedes_the_fixed_none_answer(rag: Rag) -> None:
    assert rag.ask(question="Should I invest in this?").text == f"{LI11_REFUSAL} {NONE_ANSWER}"


@pytest.mark.parametrize("mode", ["founder_advisor", "mentor"])
def test_advs_t65_the_guard_is_for_investors_only(rag: Rag, mode: str) -> None:
    question = "Should I invest in ads or in Beta Labs?"
    rag.seed(("Acme costs 40 dollars.", 0.95), question=question)
    answer = rag.ask(question=question, mode=mode, other_startup_names=["Beta Labs"])
    assert LI11_REFUSAL not in answer.text and answer.meta["route"] == "kb"
