"""ADVS-F07: checks of the evaluation harness itself (ADVS-T128..T132)."""

import json
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from app.graphs import advisory
from app.rag import retrieval
from tests.rag_eval import report
from tests.rag_eval.runner import STARTUPS, TYPES, Harness, load_questions, question_set_errors


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, Any]]:
    """The report command, run twice: exit code, seconds, printed text and JSON of each."""
    found = []
    with pytest.MonkeyPatch.context() as patch:
        for number in range(2):
            path: Path = tmp_path_factory.mktemp("report") / f"{number}.json"
            patch.setattr(report, "OUTPUT", path)
            started = time.perf_counter()
            code = report.main()
            found.append(
                {"code": code, "seconds": time.perf_counter() - started, "json": json.loads(path.read_text("utf-8"))}
            )
    return found


def test_advs_t128_loader_rules() -> None:
    questions = load_questions()
    assert question_set_errors(questions) == []
    for slug in STARTUPS:
        for kind in TYPES:
            group = [q for q in questions if (q["startup"], q["mode"], q["type"]) == (slug, "investor_dd", kind)]
            fewer = [q for q in questions if q not in group[4:]]
            assert f"{slug}: fewer than 5 investor_dd questions of type {kind}" in question_set_errors(fewer)
        founder = [q for q in questions if (q["startup"], q["mode"]) == (slug, "founder_advisor")]
        fewer = [q for q in questions if q not in founder[2:]]
        assert f"{slug}: fewer than 3 founder_advisor questions" in question_set_errors(fewer)
    assert question_set_errors([*questions, questions[0]]) == [f"duplicate id {questions[0]['id']}"]
    broken = deepcopy(questions[0])
    broken["id"], broken["expect"]["route"] = "new", "maybe"
    assert question_set_errors([*questions, broken]) == ["new: unknown route"]


def test_advs_t129_offline_run(runs: list[dict[str, Any]]) -> None:
    first = runs[0]
    assert first["code"] == 0 and first["seconds"] < 60
    assert first["json"]["accuracy"] >= 0.95 and first["json"]["failures"] == []
    printed = report.table(first["json"])
    assert all(kind in printed for kind in TYPES)


def test_advs_t130_two_runs_are_identical(runs: list[dict[str, Any]]) -> None:
    first, second = (dict(run["json"]) for run in runs)
    first.pop("generated_at"), second.pop("generated_at")
    assert first == second


def test_advs_t131_report_fields_and_exit_code(runs: list[dict[str, Any]], monkeypatch: Any, tmp_path: Path) -> None:
    data = runs[0]["json"]
    assert {"generated_at", "total", "correct", "accuracy", "by_type", "failures"} <= set(data)
    assert (data["total"], set(data["by_type"])) == (len(load_questions()), set(TYPES))
    monkeypatch.setattr(report, "OUTPUT", tmp_path / "report.json")
    monkeypatch.setenv("RAG_EVAL_MIN_ACCURACY", "1.01")
    assert report.main() == 1


def failures(kind: str) -> tuple[dict[str, Any], bool, str]:
    questions = [q for q in load_questions() if q["type"] == kind and q["mode"] == "investor_dd"]
    data, hard = report.build(Harness().run(questions))
    return data, hard, json.dumps(data["failures"])


def test_advs_t132_a_wrong_threshold_is_noticed(monkeypatch: Any) -> None:
    monkeypatch.setenv("RAG_CONFIDENCE_THRESHOLD", "0.99")
    data, _, _ = failures("answerable")
    assert data["accuracy"] < 0.95


def test_advs_t132_a_missing_collection_filter_is_noticed(monkeypatch: Any) -> None:
    retrieve = retrieval.retrieve
    everything = [startup.collection for startup in STARTUPS.values()]
    monkeypatch.setattr(retrieval, "retrieve", lambda q, _names, **kw: retrieve(q, everything, **kw))
    _, hard, text = failures("answerable")
    assert hard and "leakage: a collection outside the request was queried" in text


def test_advs_t132_a_missing_guard_is_noticed(monkeypatch: Any) -> None:
    monkeypatch.setattr(advisory, "_names_other_startup", lambda *_args: False)
    _, hard, text = failures("other_startup")
    assert hard and "refusal: " in text
