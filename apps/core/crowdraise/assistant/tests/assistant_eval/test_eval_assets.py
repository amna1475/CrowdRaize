# mypy: ignore-errors
"""ASST-F04: the evaluation set (docs/16-asst/tests/README.md §5, T39 to T42). `make assistant-eval` runs only this
module; `LIVE=1` uses the real model, needs its API key and costs money."""

import json
import os
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from subprocess import DEVNULL, Popen

import httpx
import jsonschema
import pytest

from crowdraise.assistant.tests.assistant_eval import runner
from crowdraise.contracts.models import Contract
from crowdraise.contracts.tests.helpers import client_for
from crowdraise.funding.tests.support import dcc, fund_env  # noqa: F401 - fixtures
from crowdraise.platform.tests.pipeline.conftest import (  # noqa: F401 - core_server is a fixture
    APPS,
    _wait_live,
    core_server,
    free_port,
    service_env,
)

LIVE = os.environ.get("ASSISTANT_EVAL_LIVE") == "1"
QUESTIONS = Path(os.environ.get("ASSISTANT_EVAL_QUESTIONS") or runner.HERE / "questions.json")


@pytest.fixture
def ai_url(core_server, tmp_path, settings, monkeypatch) -> Iterator[str]:  # noqa: F811
    """The real AI service in its own process, pointed at this test's Core."""
    python = APPS / "ai" / ".venv" / "bin" / "python"
    if not python.exists():
        pytest.fail("AI service virtualenv missing: run 'uv sync' in apps/ai first")
    port = free_port()
    env = {**os.environ, **service_env(), "CORE_URL": core_server.url, "PROVIDER_LLM": "real" if LIVE else "fake"}
    log = tmp_path / "ai.log"
    with log.open("wb") as sink:
        process = Popen(  # noqa: S603
            [str(python), "-m", "uvicorn", "--factory", "tests.assistant_eval_app:create_app", "--port", str(port)],
            cwd=APPS / "ai",
            env=env,
            stdout=sink,
            stderr=sink,
            stdin=DEVNULL,
        )
        url = f"http://127.0.0.1:{port}"
        try:
            _wait_live(url, process, "AI service")
            monkeypatch.setenv("PROVIDER_LLM", "real")  # Core's HTTP client to the AI service
            settings.AI_SERVICE_URL = url
            settings.THROTTLE_AI_USER = "1000/min"
            yield url
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_asst_t39_the_question_set_is_valid_and_covers_every_intent():
    questions = runner.load("questions.json")
    jsonschema.validate(questions, runner.load("questions.schema.json"))
    plain = [q for q in questions if not q["expect_refusal"] and not q["expect_advice_refusal"]]
    per_intent = Counter(intent for q in plain for intent in q["expected_intents"])
    intents = ("sprint_progress", "velocity", "blockers", "milestone_status", "notion_notes", "financials")
    assert all(per_intent[i] >= 3 for i in (*intents, "contract_status", "general")), per_intent
    assert sum(q["expect_refusal"] for q in questions) >= 5
    assert sum(q["expect_advice_refusal"] for q in questions) >= 5


@pytest.mark.django_db(transaction=True)
def test_asst_t40_evaluation(ai_url, dcc, fund_env):  # noqa: F811
    questions = json.loads(QUESTIONS.read_text())
    jsonschema.validate(questions, runner.load("questions.schema.json"))
    investor, startups = runner.seed(dcc)
    report = runner.evaluate(questions, investor, startups, ai_url, LIVE)
    print("\n" + report.table(LIVE))  # noqa: T201 - the table is the command's output
    assert report.meets(LIVE), report.table(LIVE)


@pytest.mark.django_db(transaction=True)
def test_asst_t41_a_wrong_expected_figure_fails_and_names_the_question(ai_url, dcc, fund_env):  # noqa: F811
    wrong = dict(runner.load("questions.json")[0], expected_figures=["12.3%"])
    investor, startups = runner.seed(dcc)
    report = runner.evaluate([wrong], investor, startups, ai_url, LIVE)
    assert not report.meets(False) and wrong["question"] in report.failures[0]


@pytest.mark.django_db(transaction=True)
def test_asst_t45_a_terminated_contract_is_refused_and_its_history_stays(ai_url, dcc, fund_env):  # noqa: F811
    investor, startups = runner.seed(dcc)
    borealis = startups["borealis"]
    item = next(q for q in runner.load("questions.json") if q["question"] == "Is the contract active?")
    script = {"assistant_classify": item["script"]["labels"], "assistant_answer": item["script"]["answer"]}
    httpx.post(f"{ai_url}/__script", json=script, timeout=5).raise_for_status()
    first = runner._ask(investor, item["question"], borealis)
    assert first[-1][1]["refused"] is False and any(name == "tool_call" for name, _ in first)
    Contract.objects.filter(investor=investor, startup=borealis).update(status="TERMINATED")
    second = runner._ask(investor, item["question"], borealis)
    assert second[-1][1]["refused"] is True and not any(name == "tool_call" for name, _ in second)
    history = client_for(investor).get("/api/v1/assistant/history", {"startup_id": str(borealis.pk)}).json()
    assert [row["refused"] for row in history["results"] if row["role"] == "assistant"] == [True, False]


def test_asst_t42_only_the_eval_target_can_start_the_live_run():
    makefile = (APPS.parent / "Makefile").read_text()
    assert makefile.count("ASSISTANT_EVAL_LIVE") == 1
    target = makefile.split("\nassistant-eval:")[1].split("\n\n")[0]
    assert "ASSISTANT_EVAL_LIVE=$(LIVE)" in target
