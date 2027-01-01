# mypy: ignore-errors
"""Fixtures of the ADVS tests (docs/07-advs/tests/README.md section 1)."""

from unittest import mock

import pytest

from crowdraise.advisory import tasks
from crowdraise.events.tasks import dispatch_event
from crowdraise.events.testing import drain
from crowdraise.platform import ai, providers


@pytest.fixture(autouse=True)
def _no_ai_hooks():
    """Tests register the hooks they need; the ones of the app come back afterwards."""
    saved = list(ai._pre_call), list(ai._post_call)
    ai.clear_hooks()
    yield
    ai._pre_call[:], ai._post_call[:] = saved


@pytest.fixture
def fake_ai():
    return providers.get("llm")


class Indexing:
    """Runs code with its on-commit work. Index tasks are listed in `queued` and run at once when `execute` is set."""

    def __init__(self, capture):
        self._capture = capture
        self.queued = []
        self.execute = True

    def delay(self, *args):
        self.queued.append(args)
        if self.execute:
            tasks.index_source_task.apply(args=args)

    def run(self, fn, *args, **kwargs):
        with self._capture(execute=True):
            return fn(*args, **kwargs)

    def drain(self):
        """Handle every outbox event, then the index tasks they queued."""
        return self.run(drain)


@pytest.fixture
def indexing(django_capture_on_commit_callbacks):
    runner = Indexing(django_capture_on_commit_callbacks)
    with (
        mock.patch.object(tasks.index_source_task, "delay", side_effect=runner.delay),
        mock.patch.object(dispatch_event, "delay"),
    ):
        yield runner
