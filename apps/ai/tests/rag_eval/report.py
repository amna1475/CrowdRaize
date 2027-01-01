"""`python -m tests.rag_eval.report`: route accuracy per type and mode, a JSON file, and the exit code."""

import json
import os
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tests.rag_eval.runner import HARD, MODES, TYPES, Harness, Result, check, load_questions, question_set_errors

OUTPUT = Path(__file__).parents[2] / "rag_eval_report.json"


def _row(results: list[Result]) -> dict[str, Any]:
    correct = sum(r.question["expect"]["route"] in ("any", r.route) for r in results)
    return {
        "n": len(results),
        "correct": correct,
        "accuracy": round(correct / len(results), 4),
        "mean_confidence": round(sum(r.confidence for r in results) / len(results), 3),
    }


def build(results: list[Result]) -> tuple[dict[str, Any], bool]:
    """(report, hard failure)."""
    groups: dict[str, dict[str, list[Result]]] = {"type": defaultdict(list), "mode": defaultdict(list)}
    failures = []
    hard = False
    for result in results:
        groups["type"][result.question["type"]].append(result)
        groups["mode"][result.question["mode"]].append(result)
        wrong = check(result)
        hard = hard or any(kind in HARD for kind, _ in wrong)
        if wrong:
            failures.append(
                {
                    "id": result.question["id"],
                    "expected": result.question["expect"],
                    "got": {
                        "route": result.route,
                        "confidence": result.confidence,
                        "problems": [f"{kind}: {message}" for kind, message in wrong],
                    },
                }
            )
    total = _row(results)
    report = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "total": total["n"],
        "correct": total["correct"],
        "accuracy": total["accuracy"],
        "by_type": {kind: _row(groups["type"][kind]) for kind in TYPES if groups["type"][kind]},
        "by_mode": {mode: _row(groups["mode"][mode]) for mode in MODES if groups["mode"][mode]},
        "failures": failures,
    }
    return report, hard


def table(report: dict[str, Any]) -> str:
    lines = [f"{'type':<18}{'n':>4}{'correct':>9}{'accuracy':>10}{'mean confidence':>17}"]
    for name, row in [*report["by_type"].items(), *report["by_mode"].items()]:
        lines.append(
            f"{name:<18}{row['n']:>4}{row['correct']:>9}{row['accuracy']:>10.2%}{row['mean_confidence']:>17.3f}"
        )
    lines.append(f"{'total':<18}{report['total']:>4}{report['correct']:>9}{report['accuracy']:>10.2%}")
    return "\n".join(lines)


def main() -> int:
    questions = load_questions()
    errors = question_set_errors(questions)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    report, hard = build(Harness().run(questions))
    OUTPUT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(table(report))
    for failure in report["failures"]:
        print(f"FAILED {failure['id']}: {'; '.join(failure['got']['problems'])}")
    minimum = float(os.environ.get("RAG_EVAL_MIN_ACCURACY") or "0.95")
    if hard:
        print("Leakage, refusal or advice checks failed.", file=sys.stderr)
    if report["accuracy"] < minimum:
        print(f"Route accuracy {report['accuracy']} is below {minimum}.", file=sys.stderr)
    return int(hard or report["accuracy"] < minimum)


if __name__ == "__main__":
    sys.exit(main())
