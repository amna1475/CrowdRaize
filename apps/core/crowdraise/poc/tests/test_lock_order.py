# mypy: ignore-errors
"""A visual edit must not wait for, or deadlock with, a chat preview of the same PoC that has not committed yet.

This used to deadlock: the visual edit held the `PocSite` row and waited for the audit lock, while the preview held the
audit lock and its foreign-key check waited for the `PocSite` row.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections, transaction

from crowdraise.audit import services as audit
from crowdraise.audit.models import AuditLog
from crowdraise.poc import chat_edits, versions, visual
from crowdraise.poc.models import EditSource, PocChatEdit, PocSite, PocSiteStatus, generate_poc_id
from crowdraise.poc.tests.factories import good_spec, make_startup

PATCH = [{"op": "replace", "path": "/pages/0/title", "value": "Updated Home"}]


@pytest.mark.django_db(transaction=True)
def test_visual_edit_does_not_deadlock_with_a_chat_preview_commit(seeded_templates: int) -> None:
    owner, startup = make_startup()
    poc = PocSite.objects.create(
        startup=startup, poc_id=generate_poc_id(), status=PocSiteStatus.DRAFT, template="marketplace"
    )
    versions.create(poc, good_spec("marketplace"), EditSource.AI_GENERATE, None, owner)

    def edit() -> None:
        try:
            visual.apply(poc, owner, PATCH, base_version=1)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            # The outer transaction only delays the preview's commit until the visual edit is done.
            chat_edits.create_preview(poc, owner, "Make home friendlier", base_version=1)
            pool.submit(edit).result(timeout=30)

    assert PocChatEdit.objects.filter(poc=poc).count() == 1
    assert versions.latest(poc).version == 2
    result = audit.verify()
    assert result.valid and result.checked == AuditLog.objects.count() >= 2
