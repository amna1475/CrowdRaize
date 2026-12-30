from datetime import UTC, datetime
from typing import Any

import pytest

from crowdraise.funding.tests.support import dcc, fund_env, stranger  # noqa: F401 - shared FUND fixtures


@pytest.fixture(autouse=True)
def clock(time_machine: Any) -> Any:
    """Every DIST test starts on 10 February 2027; `clock.move_to(...)` goes on. Contracts made at the start are
    active before the first quarter of 2027 ends."""
    time_machine.move_to(datetime(2027, 2, 10, 9, 0, tzinfo=UTC))
    return time_machine
