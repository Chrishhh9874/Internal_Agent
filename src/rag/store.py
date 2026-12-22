"""The storage interface the sync job and retrieval use.

PgStore (src/rag/pg_store.py) implements it on pgvector; tests use an
in-memory double.
"""

from dataclasses import dataclass
from typing import Protocol

from src.rag.chunker import Chunk
from src.rag.manifest import DocMeta


@dataclass(frozen=True)
class Hit:
    title: str
    s3_key: str
    chunk_index: int
    distance: float
    content: str


@dataclass(frozen=True)
class IndexedDocument:
    """What the store holds for a document: the source ETag and the metadata it was indexed with."""

    etag: str
    meta: DocMeta


class Store(Protocol):
    def indexed_documents(self) -> dict[str, IndexedDocument]:
        """Documents whose last ingest succeeded (status 'indexed'), by key."""
        ...

    def replace_document(self, meta: DocMeta, etag: str, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        """In one transaction: upsert the document as 'indexed', delete its old chunks, insert the new ones."""
        ...

    def mark_failed(self, meta: DocMeta, etag: str, error: str) -> None: ...

    def delete_missing(self, keep_keys: set[str]) -> int:
        """Delete documents (and their chunks) whose key is not in keep_keys; return how many."""
        ...

    def search(self, query_embedding: list[float], k: int) -> list[Hit]: ...
