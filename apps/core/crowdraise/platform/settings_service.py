"""Read and change platform settings (PLAT-F20): `from crowdraise.platform import settings as platform_settings`.

Reads go through the Django cache (`psetting:<key>`, 60 s) and are invalidated on write: immediately in the writing
process, within 60 s in other processes that already cached the old value. Writes are audited and emit
`settings.changed`. There is no HTTP endpoint here; the Super Admin API is ADMN-F02.
"""

import copy
from collections.abc import Callable, Iterable
from typing import Any

import structlog
from django.core.cache import cache
from django.db import transaction

from crowdraise import events
from crowdraise.accounts.models import User
from crowdraise.audit import services as audit
from crowdraise.audit.pii import assert_no_pii
from crowdraise.platform.errors import DomainError
from crowdraise.platform.models import PlatformSetting
from crowdraise.platform.settings_registry import GATE_KEYS, REGISTRY, InvalidValue, SettingDef

logger = structlog.get_logger(__name__)

CACHE_SECONDS = 60
REASON_MIN, REASON_MAX = 10, 2000
HELD = "HELD_PAYMENTS_ENABLED"

Validator = Callable[[Any], None]
_validators: dict[str, list[Validator]] = {}


def _cache_key(key: str) -> str:
    return f"psetting:{key}"


def _definition(key: str) -> SettingDef:
    try:
        return REGISTRY[key]
    except KeyError:
        raise KeyError(f"unknown platform setting {key!r}") from None


def _stored(definition: SettingDef) -> Any:
    """The stored JSON value (the default when there is no row), from the cache when possible."""
    cached = cache.get(_cache_key(definition.key))
    if cached is not None:
        return cached["v"]
    row = PlatformSetting.objects.filter(key=definition.key).only("value").first()
    value = row.value if row is not None else copy.deepcopy(definition.default)
    cache.set(_cache_key(definition.key), {"v": value}, CACHE_SECONDS)
    return value


def get(key: str) -> Any:
    """The typed value: `bool`, `int`, `str`, `Decimal` (fees, thresholds), a dict, or None. Unknown key: `KeyError`."""
    definition = _definition(key)
    stored = _stored(definition)
    return definition.to_python(stored) if stored is not None else None


def get_many(keys: Iterable[str]) -> dict[str, Any]:
    return {key: get(key) for key in keys}


def public() -> dict[str, Any]:
    """The settings the frontend may see, JSON-safe (decimals as strings)."""
    return {d.key: _stored(d) for d in REGISTRY.values() if d.public}


def register_validator(key: str, fn: Validator) -> None:
    """Add a check for `key`: `fn(typed_value)` raises `DomainError` to reject. Runs on every write to that key."""
    _definition(key)
    _validators.setdefault(key, []).append(fn)


def clear_validators() -> None:
    _validators.clear()


def _field_error(field: str, message: str) -> DomainError:
    return DomainError("validation_error", "Invalid input.", 400, {"fields": {field: [message]}})


def _normalize(key: str, value: Any) -> Any:
    definition = _definition(key)
    try:
        stored = definition.normalize(value)
        assert_no_pii({"value": stored})
    except InvalidValue as exc:
        raise _field_error("value", f"{key}: {exc}") from None
    except ValueError:
        raise _field_error("value", f"{key}: must not contain personal data.") from None
    if stored is not None:
        typed = definition.to_python(stored)
        for validator in _validators.get(key, []):
            validator(typed)
    return stored


def _check_gate(final: dict[str, Any]) -> None:
    if final[HELD] is not True:
        return
    missing = [ref for ref in GATE_KEYS if not final[ref]]
    if missing:
        raise DomainError(
            "launch_gate_not_met",
            "Held payments need Stripe's written approval and a counsel opinion recorded first.",
            422,
            {"missing": missing},
        )


def set(key: str, value: Any, *, actor: User | None, reason: str) -> None:  # noqa: A001
    set_many({key: value}, actor=actor, reason=reason)


def set_many(changes: dict[str, Any], *, actor: User | None, reason: str) -> None:
    """Apply several settings in one transaction. The launch gate is checked on the final state, so the two refs and
    `HELD_PAYMENTS_ENABLED=true` can be set together. Unchanged values write nothing, audit nothing and emit nothing."""
    if not changes:
        return
    for key in changes:
        _definition(key)
    text = reason.strip() if isinstance(reason, str) else ""
    if not REASON_MIN <= len(text) <= REASON_MAX:
        raise _field_error("reason", f"Give a reason of {REASON_MIN} to {REASON_MAX} characters.")
    try:
        assert_no_pii({"reason": text})
    except ValueError:
        raise _field_error("reason", "The reason must not contain personal data.") from None
    normalized = {key: _normalize(key, value) for key, value in changes.items()}

    gate_involved = any(key == HELD or key in GATE_KEYS for key in normalized)
    lock_keys = sorted({*normalized, *((HELD, *GATE_KEYS) if gate_involved else ())})
    with transaction.atomic():
        rows = _lock_rows(lock_keys)
        before = {key: rows[key].value for key in rows}
        final = {k: before.get(k, REGISTRY[k].default) for k in (HELD, *GATE_KEYS)}
        final.update({k: v for k, v in normalized.items() if k in final})
        _check_gate(final)
        changed = [key for key in sorted(normalized) if normalized[key] != before[key]]
        for key in changed:
            row = rows[key]
            row.value, row.value_type, row.updated_by, row.reason = (
                normalized[key],
                REGISTRY[key].value_type,
                actor,
                text,
            )
            row.save(update_fields=["value", "value_type", "updated_by", "reason", "updated_at"])
            audit.record(
                actor=actor,
                action="settings.changed",
                target_type="platform_setting",
                target_id=key,
                before={"value": before[key]},
                after={"value": normalized[key]},
                reason=text,
            )
            events.emit(
                "settings.changed",
                {
                    "key": key,
                    "before": before[key],
                    "after": normalized[key],
                    "actor_id": str(actor.pk) if actor else None,
                },
            )
        if changed:
            _invalidate(changed)
            transaction.on_commit(lambda: _invalidate(changed))


def _lock_rows(keys: list[str]) -> dict[str, PlatformSetting]:
    """Rows for `keys` (created with the default when missing), locked in key order so writers cannot deadlock."""
    rows: dict[str, PlatformSetting] = {}
    for key in keys:
        definition = REGISTRY[key]
        PlatformSetting.objects.get_or_create(
            key=key, defaults={"value": copy.deepcopy(definition.default), "value_type": definition.value_type}
        )
        rows[key] = PlatformSetting.objects.select_for_update().get(key=key)
    return rows


def _invalidate(keys: Iterable[str]) -> None:
    cache.delete_many([_cache_key(key) for key in keys])
