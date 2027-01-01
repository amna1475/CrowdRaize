"""Wording that would be investment advice (LI-11). Applied to every answer of the run."""

import re

FORBIDDEN_ADVICE = (
    r"you should (invest|buy|back)",
    r"i recommend",
    r"good investment",
    r"worth investing",
    r"invest (in|\$)",
    r"put (in )?\$",
)
_FORBIDDEN = re.compile("|".join(FORBIDDEN_ADVICE), re.IGNORECASE)


def forbidden_advice(text: str) -> str | None:
    """The first forbidden phrase in the text, or None."""
    found = _FORBIDDEN.search(text)
    return found.group(0) if found else None
