"""structlog JSON logging for the AI service, with the same key-based redaction as Core."""

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

REDACTED = "[REDACTED]"
_SUBSTRING_MARKERS = ("password", "token", "secret", "authorization", "cookie", "id_number", "card")
_SEGMENT_MARKERS = frozenset({"ssn", "ein", "tin"})
_SEGMENT_SPLIT = re.compile(r"[^a-z0-9]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def _is_sensitive(key: str) -> bool:
    lowered = key.lower()
    if any(marker in lowered for marker in _SUBSTRING_MARKERS):
        return True
    segments = _SEGMENT_SPLIT.split(_CAMEL_BOUNDARY.sub("_", key).lower())
    return any(segment in _SEGMENT_MARKERS for segment in segments)


def redact(obj: Any) -> Any:
    """A copy of `obj` with the value of every sensitive key, at any depth, replaced by "[REDACTED]"."""
    if isinstance(obj, Mapping):
        return {
            key: REDACTED if isinstance(key, str) and _is_sensitive(key) else redact(value)
            for key, value in obj.items()
        }
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact(item) for item in obj)
    return obj


def _redact_processor(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    redacted: MutableMapping[str, Any] = redact(event_dict)
    return redacted


def _add_service(_logger: Any, _method: str, event_dict: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    event_dict.setdefault("service", "ai")
    return event_dict


def configure_logging(level: str = "INFO") -> None:
    # httpx logs full URLs at INFO, and a tool call's query string holds words from the investor's question.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    numeric = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
            _add_service,
            structlog.processors.format_exc_info,
            _redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=False,
    )
