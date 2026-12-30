"""`FakeState`: where the fake payment provider keeps its world (FUND-F02).

`FAKE_PAYMENTS_STORE=memory` (default under pytest): one process-wide dict, cleared by `fake_payments.reset()`.
`FAKE_PAYMENTS_STORE=redis` (dev, demo): Redis keys under `fakepay:` so the API, workers and the simulate endpoint
share one world. Dev-only: updates are read-modify-write, not atomic across processes.
"""

import json
import threading
from typing import Any

import redis
from django.conf import settings

PREFIX = "fakepay:"


class _MemoryStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._hashes: dict[str, dict[str, str]] = {}
            self._counters: dict[str, int] = {}
            self._lists: dict[str, list[str]] = {}

    def hget(self, name: str, key: str) -> str | None:
        return self._hashes.get(name, {}).get(key)

    def hset(self, name: str, key: str, value: str) -> None:
        with self._lock:
            self._hashes.setdefault(name, {})[key] = value

    def hdel(self, name: str, key: str) -> None:
        with self._lock:
            self._hashes.get(name, {}).pop(key, None)

    def incr(self, name: str) -> int:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + 1
            return self._counters[name]

    def incrby(self, name: str, delta: int) -> int:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + delta
            return self._counters[name]

    def rpush(self, name: str, value: str) -> None:
        with self._lock:
            self._lists.setdefault(name, []).append(value)

    def lrange(self, name: str) -> list[str]:
        return list(self._lists.get(name, []))


class _RedisStore:
    def __init__(self) -> None:
        self._client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=2)

    def reset(self) -> None:
        keys = list(self._client.scan_iter(f"{PREFIX}*"))
        if keys:
            self._client.delete(*keys)

    def hget(self, name: str, key: str) -> str | None:
        value = self._client.hget(PREFIX + name, key)
        return None if value is None else str(value)

    def hset(self, name: str, key: str, value: str) -> None:
        self._client.hset(PREFIX + name, key, value)

    def hdel(self, name: str, key: str) -> None:
        self._client.hdel(PREFIX + name, key)

    def incr(self, name: str) -> int:
        return int(self._client.incr(f"{PREFIX}n:{name}"))

    def incrby(self, name: str, delta: int) -> int:
        return int(self._client.incrby(f"{PREFIX}n:{name}", delta))

    def rpush(self, name: str, value: str) -> None:
        self._client.rpush(f"{PREFIX}list:{name}", value)

    def lrange(self, name: str) -> list[str]:
        return [str(v) for v in self._client.lrange(f"{PREFIX}list:{name}", 0, -1)]


_memory = _MemoryStore()
_redis_store: _RedisStore | None = None


class FakeState:
    """JSON documents by collection, per-prefix id counters and append-only lists."""

    def __init__(self) -> None:
        global _redis_store
        if settings.FAKE_PAYMENTS_STORE == "redis":
            if _redis_store is None:
                _redis_store = _RedisStore()
            self._store: _MemoryStore | _RedisStore = _redis_store
        else:
            self._store = _memory

    def next_id(self, prefix: str) -> str:
        return f"{prefix}_{self._store.incr(prefix)}"

    def add(self, counter: str, delta: int) -> int:
        """Change a running total atomically and return it (`delta` 0 reads it)."""
        return self._store.incrby(counter, delta)

    def get(self, collection: str, key: str) -> dict[str, Any] | None:
        raw = self._store.hget(collection, key)
        return None if raw is None else dict(json.loads(raw))

    def put(self, collection: str, key: str, doc: dict[str, Any]) -> None:
        self._store.hset(collection, key, json.dumps(doc, sort_keys=True))

    def delete(self, collection: str, key: str) -> None:
        self._store.hdel(collection, key)

    def append(self, name: str, item: Any) -> None:
        self._store.rpush(name, json.dumps(item, sort_keys=True))

    def items(self, name: str) -> list[Any]:
        return [json.loads(raw) for raw in self._store.lrange(name)]

    def reset(self) -> None:
        self._store.reset()
