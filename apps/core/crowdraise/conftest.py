import json
import logging
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest


class JsonLogCollector(logging.Handler):
    """Renders records with the real stdout JSON formatter and keeps the parsed lines."""

    def __init__(self, formatter: logging.Formatter) -> None:
        super().__init__()
        self.setFormatter(formatter)
        self.lines: list[dict[str, Any]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(json.loads(self.format(record)))


@pytest.fixture
def json_logs() -> Iterator[list[dict[str, Any]]]:
    """JSON log lines exactly as Core writes them to stdout (same formatter, processors and redaction)."""
    root = logging.getLogger()
    formatter = next(h.formatter for h in root.handlers if h.formatter is not None)
    collector = JsonLogCollector(formatter)
    root.addHandler(collector)
    try:
        yield collector.lines
    finally:
        root.removeHandler(collector)


@pytest.fixture(autouse=True, scope="session")
def _flush_skips_audit_table() -> Iterator[None]:
    """Django empties tables after a `transaction=True` test with TRUNCATE, which the audit table's append-only
    trigger refuses even when the table is empty. Leave that table out of the flush; the fixture below empties it."""
    from django.db.backends.postgresql.operations import DatabaseOperations

    original = DatabaseOperations.sql_flush

    def sql_flush(self: Any, style: Any, tables: Any, *args: Any, **kwargs: Any) -> Any:
        return original(self, style, [t for t in tables if t != "audit_auditlog"], *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DatabaseOperations, "sql_flush", sql_flush)
        yield


@pytest.fixture(autouse=True)
def _empty_audit_table_for_transactional_tests(request: pytest.FixtureRequest) -> Iterator[None]:
    """Rows committed by a `transaction=True` test must not leak into the next test: delete them with the triggers
    off (only the table owner can do that)."""
    marker = request.node.get_closest_marker("django_db")
    transactional = marker is not None and marker.kwargs.get("transaction", False)
    if transactional:
        request.getfixturevalue("transactional_db")
    yield
    if transactional:
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE audit_auditlog DISABLE TRIGGER USER")
            cursor.execute("DELETE FROM audit_auditlog")
            cursor.execute("ALTER TABLE audit_auditlog ENABLE TRIGGER USER")


@pytest.fixture(autouse=True)
def _audit_entries_without_commit(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test without `transaction=True` runs in a transaction that is never committed, so audit entries, which are
    normally appended at commit, are appended at once there."""
    from crowdraise.audit.db.base import DatabaseWrapper

    marker = request.node.get_closest_marker("django_db")
    committing = marker is not None and marker.kwargs.get("transaction", False)
    if not committing and not {"transactional_db", "live_server"} & set(request.fixturenames):
        monkeypatch.setattr(DatabaseWrapper, "appends_audit_at_commit", False)


@pytest.fixture(autouse=True, scope="session")
def _celery_in_memory_broker() -> Iterator[None]:
    """Tests never publish to the real Redis broker (stale messages would reach a developer's worker); the one test
    that needs a real worker publishes through its own connection."""
    from config.celery import app

    app.conf.update(broker_url="memory://")
    yield


@pytest.fixture(autouse=True)
def _reset_providers() -> Iterator[None]:
    """Provider instances, overrides and circuit-breaker states never leak from one test to the next."""
    from crowdraise.platform.providers import testing

    testing.reset()
    yield
    testing.reset()


@pytest.fixture(autouse=True, scope="session")
def _isolated_test_cache() -> Iterator[None]:
    """Use real Redis, but never let one test run flush the app's or another run's MFA challenges."""
    from django.conf import settings
    from django.test.utils import override_settings

    caches = {
        **settings.CACHES,
        "default": {
            **settings.CACHES["default"],
            "BACKEND": "crowdraise.testing.cache.IsolatedRedisCache",
            "KEY_PREFIX": f"pytest-{uuid4().hex}",
        },
    }
    with override_settings(CACHES=caches):
        yield


@pytest.fixture(autouse=True)
def _clean_throttle_cache() -> Iterator[None]:
    """Cached throttle counters never leak between tests. Redis being down is tolerated:
    the throttles and the quota fail open."""
    import redis
    from django.core.cache import cache

    def clear() -> None:
        try:
            cache.clear()
        except (redis.RedisError, OSError):  # nothing to clean when Redis is unreachable
            return

    clear()
    yield
    clear()


@pytest.fixture(autouse=True)
def _clear_platform_setting_cache() -> Iterator[None]:
    """Cached platform settings never leak between tests (the database is rolled back, the cache is not)."""
    from django.core.cache import cache

    from crowdraise.platform.settings_registry import REGISTRY

    keys = [f"psetting:{key}" for key in REGISTRY]
    from crowdraise.platform import settings_service

    saved = {key: list(fns) for key, fns in settings_service._validators.items()}
    cache.delete_many(keys)
    yield
    cache.delete_many(keys)
    settings_service._validators.clear()  # validators a test added go; the ones registered at startup stay
    settings_service._validators.update(saved)
