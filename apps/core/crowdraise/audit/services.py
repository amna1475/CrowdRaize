"""Appending to and verifying the hash chain."""

import hashlib
import hmac
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from django.conf import settings
from django.db import connection, transaction
from django.db.backends.base.base import BaseDatabaseWrapper
from django.utils import timezone

from crowdraise.audit.models import AuditLog
from crowdraise.audit.pii import assert_no_pii
from crowdraise.platform.canonical import canonical_json
from crowdraise.platform.logging import redact

AUDIT_LOCK_ID = 0x41554449  # "AUDI": the one advisory lock that serializes appends
GENESIS_HASH = "0" * 64
ROLES = frozenset({"unassigned", "founder", "investor", "engineer", "admin", "super_admin", "system", "service"})
VERIFY_CHUNK = 1_000

RoleResolver = Callable[[Any], str]


def _default_role_resolver(user: Any) -> str:
    return str(user.role)


_role_resolver: RoleResolver = _default_role_resolver


def register_role_resolver(resolver: RoleResolver) -> None:
    """AUTH replaces the default (`user.role`) so a Super Admin is recorded as `super_admin`."""
    global _role_resolver
    _role_resolver = resolver


def format_ts(ts: datetime) -> str:
    """ISO-8601 UTC with microseconds, the form that is hashed and exported."""
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def compute_hash(prev_hash: str, entry: dict[str, Any]) -> str:
    key: bytes = settings.AUDIT_HMAC_KEY
    message = prev_hash.encode() + canonical_json(entry).encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _entry(row: AuditLog) -> dict[str, Any]:
    return {
        "seq": row.seq,
        "ts": format_ts(row.ts),
        "actor_id": str(row.actor_id) if row.actor_id else None,
        "actor_role": row.actor_role,
        "action": row.action,
        "target_type": row.target_type,
        "target_id": row.target_id,
        "data": row.data,
    }


def export_dict(row: AuditLog) -> dict[str, Any]:
    """Every field of an entry as plain JSON values (the export format)."""
    return {**_entry(row), "prev_hash": row.prev_hash, "hash": row.hash}


def _plain(value: Any) -> Any:
    """JSON round trip, so what is hashed is exactly what the database returns (UUIDs and dates become strings)."""
    return json.loads(json.dumps(value, default=str))


def _resolve_actor(actor: Any) -> tuple[Any, str, dict[str, Any]]:
    if actor is None:
        return None, "system", {}
    if isinstance(actor, str):
        if not actor.startswith("service:") or len(actor) == len("service:"):
            raise ValueError('actor must be a User, None or "service:<name>"')
        return None, "service", {"service": actor.split(":", 1)[1]}
    return actor.pk, _role_resolver(actor), {}


def record(
    *,
    actor: Any,
    action: str,
    target_type: str,
    target_id: object,
    data: dict[str, Any] | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> AuditLog:
    """Record one entry. Call it inside the transaction of the change it describes; it joins that transaction.

    The entry is checked now and appended just before COMMIT, so the lock that serializes appends is the last lock the
    transaction takes and cannot be part of a deadlock. Until then the returned row has no `seq`, `ts` or `hash`, and
    the entry cannot be queried. Rolling back, also to a savepoint, drops the entry.

    `actor` is a `User`, `None` (system) or `"service:<name>"` (the name is kept in `data["service"]`).
    Raises `ValueError` for personal data (see `crowdraise.audit.pii`) or over-long fields.
    """
    actor_id, role, extra = _resolve_actor(actor)
    if role not in ROLES:
        raise ValueError(f"unknown actor role {role!r}")
    target = str(target_id)
    for name, value, limit in (("action", action, 100), ("target_type", target_type, 64), ("target_id", target, 64)):
        if not value or len(value) > limit:
            raise ValueError(f"{name} must be 1-{limit} characters")

    payload: dict[str, Any] = redact(data) if data else {}
    if before is not None or after is not None or reason is not None:
        payload = {**payload, "before": redact(before), "after": redact(after), "reason": reason}
    payload = _plain({**payload, **extra})
    assert_no_pii(payload)

    row = AuditLog(
        actor_id=actor_id, actor_role=role, action=action, target_type=target_type, target_id=target, data=payload
    )
    with transaction.atomic(savepoint=False):
        if getattr(connection, "appends_audit_at_commit", False):
            transaction.on_commit(PendingEntry(row))
        else:  # another database backend: append at once rather than lose the entry
            _append([row])
    return row


@dataclass(frozen=True)
class PendingEntry:
    """A recorded entry, kept among the on-commit callbacks because Django drops those when their savepoint is rolled
    back. The database backend appends it before COMMIT; as a callback, after COMMIT, it does nothing."""

    row: AuditLog

    def __call__(self) -> None:
        return None


def append_pending(wrapper: BaseDatabaseWrapper) -> None:
    """Append the entries recorded in the transaction that `wrapper` is about to commit."""
    rows = [entry[1].row for entry in wrapper.run_on_commit if isinstance(entry[1], PendingEntry)]
    if not rows:
        return
    with wrapper.cursor() as cursor:
        # COMMIT would check deferred foreign keys while holding the audit lock, and each check locks a row.
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    _append(rows)


def _append(rows: list[AuditLog]) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [AUDIT_LOCK_ID])
    last = AuditLog.objects.order_by("-seq").values("seq", "hash").first()
    seq, prev_hash = (last["seq"], last["hash"]) if last else (0, GENESIS_HASH)
    for row in rows:
        seq += 1
        row.seq, row.ts, row.prev_hash = seq, timezone.now(), prev_hash
        row.hash = prev_hash = compute_hash(prev_hash, _entry(row))
        row.save(force_insert=True)


@dataclass(frozen=True)
class VerifyResult:
    valid: bool
    checked: int
    first_invalid_seq: int | None


def verify(from_seq: int = 1, to_seq: int | None = None) -> VerifyResult:
    """Recompute every hash from `from_seq` to `to_seq`, checking linkage and that seqs are contiguous.

    A gap is reported at the first row that follows it. The starting `prev_hash` for `from_seq > 1` is read from the
    row before it (trusted, not re-verified). Tail truncation (deleting the newest rows) cannot be detected from the
    table alone; pass `to_seq` from an external record to cover it.
    """
    if from_seq < 1:
        raise ValueError("from_seq must be at least 1")
    if from_seq == 1:
        expected_prev = GENESIS_HASH
    else:
        anchor = AuditLog.objects.filter(seq=from_seq - 1).values_list("hash", flat=True).first()
        if anchor is None:
            return VerifyResult(False, 0, from_seq)
        expected_prev = anchor
    rows = AuditLog.objects.filter(seq__gte=from_seq).order_by("seq")
    if to_seq is not None:
        rows = rows.filter(seq__lte=to_seq)
    checked = 0
    expected_seq = from_seq
    for row in _stream(rows):
        checked += 1
        if (
            row.seq != expected_seq
            or row.prev_hash != expected_prev
            or not hmac.compare_digest(row.hash, compute_hash(expected_prev, _entry(row)))
        ):
            return VerifyResult(False, checked, row.seq)
        expected_prev = row.hash
        expected_seq += 1
    return VerifyResult(True, checked, None)


def _stream(rows: Any) -> Iterator[AuditLog]:
    yield from rows.iterator(chunk_size=VERIFY_CHUNK)
