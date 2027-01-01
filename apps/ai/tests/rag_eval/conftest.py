from collections.abc import Iterator

import pytest

from tests.rag_eval.runner import Harness, Result, load_questions


@pytest.fixture(scope="package")
def harness() -> Harness:
    return Harness()


@pytest.fixture(scope="package")
def results(harness: Harness) -> Iterator[dict[str, Result]]:
    """Every question answered once, by id."""
    yield {result.question["id"]: result for result in harness.run(load_questions())}
