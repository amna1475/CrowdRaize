"""Changing a user must not wait for, or deadlock with, an open transaction that references the user and has audited.

This used to deadlock: login held the user row and waited for the audit lock, while the other transaction held the audit
lock and its foreign-key check waited for the user row.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections, transaction

from crowdraise.accounts.models import User, UserStatus
from crowdraise.accounts.status import set_status
from crowdraise.audit import services as audit
from crowdraise.audit.models import AuditLog
from crowdraise.auth import sessions
from crowdraise.auth.tests.conftest import login, make_api
from crowdraise.auth.tests.factories import PASSWORD, UserFactory, mfa_family

pytestmark = pytest.mark.django_db(transaction=True)


def sign_in(user: User) -> None:
    response = login(make_api("web"), user.email, PASSWORD)
    assert response.status_code == 200, response.content


def sign_out_everywhere(user: User) -> None:
    sessions.revoke_all(user, "logout_all")


def suspend(user: User) -> None:
    set_status(user, UserStatus.SUSPENDED, actor=None)


@pytest.mark.parametrize("change_user", [sign_in, sign_out_everywhere, suspend])
def test_changing_a_user_does_not_wait_for_an_open_audited_transaction(
    change_user: Callable[[User], None],
) -> None:
    user = UserFactory()

    def run() -> None:
        try:
            change_user(user)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            mfa_family(user)  # any row that references the user
            audit.record(actor=user, action="lock.test", target_type="user", target_id=user.pk)
            pool.submit(run).result(timeout=30)

    result = audit.verify()
    assert result.valid and result.checked == AuditLog.objects.count() >= 2
