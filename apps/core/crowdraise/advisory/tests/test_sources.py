# mypy: ignore-errors
"""ADVS-F02: documents as text (ADVS-T30)."""

from crowdraise.advisory.sources import artifact_text
from crowdraise.advisory.tests.helpers import feasibility_content
from crowdraise.startups.models import Artifact


def text(content):
    return artifact_text(Artifact(kind="feasibility", version=1, content=content))


def test_advs_t30_flattening():
    content = {
        "overview": {"summary": "Short.", "empty": "", "none": None, "strengths": ["Clear", "Simple"]},
        "money": {"ask_minor": 1_234_567, "zero_minor": 0},
        "nothing": [],
        "financials": {"projection": [{"year": 1, "net_minor": 1_200_000}]},
        "computed": {"score": 65, "verdict": "promising"},
        "facts": {"currency": "USD"},
    }
    assert text(content) == "\n".join(
        [
            "## Overview",
            "Overview / Summary: Short.",
            "Overview / Strengths:",
            "- Clear",
            "- Simple",
            "",
            "## Money",
            "Money / Ask: $12,345.67",
            "Money / Zero: $0.00",
            "",
            "## Financials",
            "Financials / Projection:",
            "year: 1; net_minor: $12,000.00",
            "",
            "## Computed",
            "Overall score: 65 (promising)",
            "",
            "## Facts",
            "Facts / Currency: USD",
        ]
    )


def test_advs_t30_another_currency():
    assert "Money / Ask: 12,345.67 EUR" in text({"money": {"ask_minor": 1_234_567}, "facts": {"currency": "EUR"}})


def test_advs_t30_a_real_report_is_complete_and_deterministic():
    content = feasibility_content()
    result = text(content)
    assert result == text(content)
    headings = [line.removeprefix("## ") for line in result.splitlines() if line.startswith("## ")]
    assert headings == [key.replace("_", " ").title() for key in content]
    assert "None" not in result and "{" not in result
    assert text({}) == ""
