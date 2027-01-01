# ruff: noqa: E501
"""Publish preconditions registry (PITCH-F08). F12 registers `flagged_reviewed`.

Issuer details (legal name, state, EIN) are optional and never block publishing (PITCH-F14)."""

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from crowdraise.accounts.models import Role, UserStatus
from crowdraise.startups import context as ctx_mod
from crowdraise.startups.artifacts import KIND_ORDER
from crowdraise.startups.models import Artifact, Startup, StartupStatus


@dataclass(frozen=True)
class PublishRequest:
    reviewed_flagged: bool = False


Check = Callable[..., list[str]]
_checks: dict[str, Check] = {}


def register(name: str, fn: Check) -> None:
    """`fn(startup)` or `fn(startup, request)` returns the missing item codes (empty when satisfied)."""
    _checks[name] = fn


def unregister(name: str) -> None:
    _checks.pop(name, None)


def run(startup: Startup, request: PublishRequest) -> list[str]:
    missing: list[str] = []
    for fn in _checks.values():
        takes_request = len(inspect.signature(fn).parameters) >= 2
        missing += fn(startup, request) if takes_request else fn(startup)
    return list(dict.fromkeys(missing))


def _status_ready(startup: Startup) -> list[str]:
    return [] if startup.status == StartupStatus.READY else ["status_ready"]


def _artifacts_ready(startup: Startup) -> list[str]:
    latest = ctx_mod.get_context(startup.pk)
    if latest is None:
        return ["artifacts_ready"]
    done = set(
        Artifact.objects.filter(startup=startup, status="ready", context_version=latest.version).values_list(
            "kind", flat=True
        )
    )
    return [] if set(KIND_ORDER) <= done else ["artifacts_ready"]


def _owner_active(startup: Startup) -> list[str]:
    owner = startup.owner
    return [] if owner.status == UserStatus.ACTIVE and owner.role == Role.FOUNDER else ["owner_active"]


def _flagged_reviewed(startup: Startup, request: PublishRequest) -> list[str]:
    from crowdraise.startups.quality import FLAGGED_PUBLISH_MODE

    latest = ctx_mod.get_context(startup.pk)
    if latest is None or request.reviewed_flagged or FLAGGED_PUBLISH_MODE != "confirm":
        return []
    flagged = Artifact.objects.filter(
        startup=startup, status="ready", context_version=latest.version, quality__status="flagged"
    ).exists()
    return ["flagged_unreviewed"] if flagged else []


register("status_ready", _status_ready)
register("artifacts_ready", _artifacts_ready)
register("owner_active", _owner_active)


register("flagged_reviewed", _flagged_reviewed)

__all__ = ["Any", "PublishRequest", "register", "run", "unregister"]
