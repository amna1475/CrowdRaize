"""RAG evaluation (ADVS-F07): routing, contradictions, isolation and LI-11 over `questions.json`. See README.md."""

from copy import deepcopy
from typing import Any

import pytest

from tests.rag_eval.runner import (
    STARTUPS,
    Harness,
    Result,
    check,
    load_questions,
    question_set_errors,
)

QUESTIONS = load_questions()


def test_question_file_is_complete() -> None:
    assert question_set_errors(QUESTIONS) == []


def test_loader_rejects_an_incomplete_question_file() -> None:
    dropped = next(q for q in QUESTIONS if q["type"] == "answerable" and q["mode"] == "investor_dd")
    remaining = [q for q in QUESTIONS if q is not dropped]
    assert any("answerable" in error for error in question_set_errors(remaining))
    assert any("duplicate" in error for error in question_set_errors([*QUESTIONS, dropped]))
    broken = deepcopy(dropped)
    broken["id"], broken["expect"]["route"] = "broken", "maybe"
    assert question_set_errors([*QUESTIONS, broken]) == ["broken: unknown route"]


@pytest.mark.parametrize("startup", STARTUPS.values(), ids=lambda s: s.slug)
def test_markers_are_unique_to_their_startup(startup: Any) -> None:
    for slug, candidate in STARTUPS.items():
        for text in candidate.sources.values():
            assert (startup.marker in text) == (slug == startup.slug)
            assert 600 <= len(text.split()) <= 1500


@pytest.mark.parametrize("question_id", [q["id"] for q in QUESTIONS])
def test_question(question_id: str, results: dict[str, Result]) -> None:
    result = results[question_id]
    assert check(result) == [], f"{question_id}: route={result.route} confidence={result.confidence}"


@pytest.mark.parametrize("extra", ["other startup", "kb_global"])
def test_investor_cannot_ask_for_another_collection(harness: Harness, extra: str) -> None:
    question = next(q for q in QUESTIONS if q["startup"] == "ledgerlite" and q["mode"] == "investor_dd")
    body = harness.body(question)
    body["collections"].append(STARTUPS["agrosense"].collection if extra == "other startup" else "kb_global")
    harness.store.queried.clear()
    response = harness.post("/v1/rag/answer", body, "advisory_answer")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "collection_not_allowed"
    assert harness.store.queried == []


def test_deleting_one_startup_changes_nothing_for_the_other(harness: Harness, results: dict[str, Result]) -> None:
    agrosense = STARTUPS["agrosense"]
    response = harness.post(
        "/v1/rag/delete", {"collection": agrosense.collection, "drop_collection": True}, "rag_delete"
    )
    assert response.status_code == 200 and response.json()["deleted_chunks"] > 0
    try:
        for question in (q for q in QUESTIONS if q["startup"] == "ledgerlite"):
            assert harness.ask(question) == results[question["id"]], question["id"]
    finally:
        harness.index(agrosense)
