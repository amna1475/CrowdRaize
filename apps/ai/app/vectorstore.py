"""The only code that talks to Chroma (ADVS-F01). Collections remember the provider and dimension that filled them."""

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import chromadb
import structlog
from chromadb.api import ClientAPI
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import InvalidCollectionException, UniqueConstraintError

from app.errors import ApiError
from app.providers.embeddings import EmbeddingProvider

logger = structlog.get_logger(__name__)

# chromadb 0.6 logs an error for every telemetry call with newer posthog releases, although telemetry is off.
logging.getLogger("chromadb.telemetry.product.posthog").setLevel(logging.CRITICAL)

KB_GLOBAL = "kb_global"
TIMEOUT_S = 10
MEMORY_URL = "memory://"
_NAME = re.compile(rf"startup_[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}|{KB_GLOBAL}")


@dataclass(frozen=True)
class Hit:
    id: str
    document: str
    metadata: dict[str, Any]
    similarity: float


def collection_name_for_startup(startup_id: UUID) -> str:
    return f"startup_{startup_id}"


def validate_collection_name(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise ApiError("collection_not_allowed", "This collection is not allowed.", 400)
    return name


@contextmanager
def _transport() -> Iterator[None]:
    try:
        yield
    except (ApiError, InvalidCollectionException):
        raise
    except Exception as exc:  # chromadb raises many transport types; none carry anything a caller can act on
        logger.error("vectorstore_unavailable", error=type(exc).__name__)
        raise ApiError("ai_unavailable", "The knowledge store is temporarily unavailable.", 503) from exc


def _connect(url: str) -> ClientAPI:
    settings = ChromaSettings(anonymized_telemetry=False)
    if url == MEMORY_URL:
        return chromadb.EphemeralClient(settings=settings)
    parts = urlsplit(url)
    ssl = parts.scheme == "https"
    client = chromadb.HttpClient(
        host=parts.hostname or "chroma", port=parts.port or (443 if ssl else 8000), ssl=ssl, settings=settings
    )
    # chromadb 0.6 has no timeout option and its HTTP session waits forever by default.
    client._server._session.timeout = TIMEOUT_S  # type: ignore[attr-defined]
    return client


class VectorStore:
    """Connects on first use, so the service starts without Chroma."""

    def __init__(self, url: str, embedder: Callable[[], EmbeddingProvider]) -> None:
        self.url = url
        self._embedder = embedder
        self._client: ClientAPI | None = None
        # One write at a time: parallel first writes to a new collection fail or even freeze Chroma 0.6 (found with
        # five sources of a new startup indexed at once). Reads are not limited.
        self._writes = Lock()

    @property
    def client(self) -> ClientAPI:
        if self._client is None:
            self._client = _connect(self.url)
        return self._client

    def _existing(self, name: str) -> Any:
        try:
            collection = self.client.get_collection(name, embedding_function=None)
        except InvalidCollectionException:
            return None
        embedder = self._embedder()
        stored = {key: (collection.metadata or {}).get(key) for key in ("embedding_provider", "dim")}
        current = {"embedding_provider": embedder.name, "dim": embedder.dim}
        if stored != current:
            raise ApiError(
                "embedding_mismatch",
                "This collection was built with a different embedding provider.",
                409,
                {
                    "collection": name,
                    "stored": {"provider": stored["embedding_provider"], "dim": stored["dim"]},
                    "current": {"provider": embedder.name, "dim": embedder.dim},
                },
            )
        return collection

    def collection(self, name: str, *, create: bool = True) -> Any:
        validate_collection_name(name)
        with _transport():
            found = self._existing(name)
            if found is not None or not create:
                return found
            embedder = self._embedder()
            metadata = {"hnsw:space": "cosine", "embedding_provider": embedder.name, "dim": embedder.dim}
            try:
                with self._writes:
                    return self.client.create_collection(
                        name, metadata=metadata, embedding_function=None, get_or_create=True
                    )
            except UniqueConstraintError:
                # Another process created it at the same moment (`get_or_create` is not atomic in Chroma). Its
                # collection is complete by then, so use that.
                found = self._existing(name)
                if found is None:
                    raise
                return found

    def upsert(
        self,
        name: str,
        ids: list[str],
        documents: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict[str, Any]],
    ) -> None:
        collection = self.collection(name)
        with self._writes, _transport():
            collection.upsert(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)

    def query(
        self, name: str, embedding: list[float], n_results: int, where: dict[str, Any] | None = None
    ) -> list[Hit]:
        collection = self.collection(name, create=False)
        if collection is None:
            return []
        with _transport():
            size = collection.count()
            if not size or n_results < 1:
                return []
            found = collection.query(
                query_embeddings=[embedding],
                n_results=min(n_results, size),
                where=where,
                include=["documents", "metadatas", "distances"],
            )
        rows = zip(found["ids"][0], found["documents"][0], found["metadatas"][0], found["distances"][0], strict=True)
        # Cosine distance is 1 - cos, so 1 - distance/2 equals (cos + 1) / 2.
        return [Hit(i, doc, dict(meta), min(1.0, max(0.0, 1 - distance / 2))) for i, doc, meta, distance in rows]

    def delete(self, name: str, where: dict[str, Any]) -> int:
        """Delete the matching chunks and return how many there were."""
        collection = self.collection(name, create=False)
        if collection is None:
            return 0
        with self._writes, _transport():
            ids = collection.get(where=where, include=[])["ids"]
            if ids:
                collection.delete(ids=ids)
        return len(ids)

    def count(self, name: str) -> int:
        collection = self.collection(name, create=False)
        if collection is None:
            return 0
        with _transport():
            return int(collection.count())

    def exists(self, name: str) -> bool:
        validate_collection_name(name)
        with _transport():
            try:
                self.client.get_collection(name, embedding_function=None)
            except InvalidCollectionException:
                return False
        return True

    def drop(self, name: str) -> int:
        """Delete the whole collection, even one built by another provider (that is how a mismatch is repaired)."""
        validate_collection_name(name)
        with self._writes, _transport():
            try:
                size = int(self.client.get_collection(name, embedding_function=None).count())
            except InvalidCollectionException:
                return 0
            self.client.delete_collection(name)
        return size

    def heartbeat(self) -> bool:
        try:
            self.client.heartbeat()
        except Exception:
            return False
        return True
