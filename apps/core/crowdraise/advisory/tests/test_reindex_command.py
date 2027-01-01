# mypy: ignore-errors
"""ADVS-F02: `reindex_rag` (ADVS-T37 and the Core side of T38)."""

import uuid
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from crowdraise.advisory.models import IndexRecord
from crowdraise.advisory.tests.helpers import with_docs
from crowdraise.matching.tests.factories import make_startup

pytestmark = pytest.mark.django_db


def reindex(indexing, *args):
    out = StringIO()
    indexing.run(call_command, "reindex_rag", *args, stdout=out)
    return out.getvalue().strip()


def test_advs_t37_dry_run_and_one_startup(indexing, fake_ai):
    first, _second = with_docs(), with_docs()
    make_startup()  # no context: nothing to index
    indexing.drain()
    fake_ai.calls.clear()
    assert reindex(indexing, "--dry-run") == "would queue 10 sources (2 startups)"
    assert fake_ai.calls == []
    assert reindex(indexing, "--startup", str(first.pk)) == "queued 5 sources (1 startups)"
    assert {call["json"]["startup_id"] for _, call in fake_ai.calls} == {str(first.pk)}
    assert len(fake_ai.calls) == 5  # indexed sources are sent again


def test_advs_t37_t38_reset_drops_the_collection_first(indexing, fake_ai):
    startup = with_docs()
    indexing.drain()
    fake_ai.calls.clear()
    reindex(indexing, "--reset")
    paths = [call["path"] for _, call in fake_ai.calls]
    assert paths == ["/v1/rag/delete", *["/v1/rag/index"] * 5]
    assert fake_ai.calls[0][1]["json"]["drop_collection"] is True
    rows = IndexRecord.objects.filter(startup=startup)
    assert (rows.count(), set(rows.values_list("status", flat=True))) == (5, {"indexed"})


def test_advs_t37_bad_startup_ids(indexing):
    for value in (str(uuid.uuid4()), str(make_startup().pk), "not-a-uuid"):
        with pytest.raises(CommandError):
            reindex(indexing, "--startup", value)
