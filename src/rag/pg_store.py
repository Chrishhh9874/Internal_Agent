"""Store on PostgreSQL + pgvector."""

import numpy as np
import psycopg
from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from src.db import SEARCH_SQL, apply_schema
from src.rag.chunker import Chunk
from src.rag.manifest import DocMeta
from src.rag.store import Hit, IndexedDocument

UPSERT_DOCUMENT = """
INSERT INTO documents (s3_key, etag, title, format, department, allowed_groups,
                       sensitivity, version_date, source_url, status, last_error, indexed_at)
VALUES (%(s3_key)s, %(etag)s, %(title)s, %(format)s, %(department)s, %(allowed_groups)s,
        %(sensitivity)s, %(version_date)s, %(source_url)s, %(status)s, %(last_error)s, now())
ON CONFLICT (s3_key) DO UPDATE SET
    etag = EXCLUDED.etag, title = EXCLUDED.title, format = EXCLUDED.format,
    department = EXCLUDED.department, allowed_groups = EXCLUDED.allowed_groups,
    sensitivity = EXCLUDED.sensitivity, version_date = EXCLUDED.version_date,
    source_url = EXCLUDED.source_url, status = EXCLUDED.status,
    last_error = EXCLUDED.last_error, indexed_at = now()
RETURNING id
"""

INSERT_CHUNK = """
INSERT INTO chunks (document_id, chunk_index, content, heading, embedding, allowed_groups, sensitivity)
VALUES (%s, %s, %s, %s, %s, %s, %s)
"""

INDEXED_DOCUMENTS = """
SELECT s3_key, etag, title, format, department, allowed_groups, sensitivity, version_date, source_url
FROM documents
WHERE status = 'indexed'
"""


def open_pool(database_url: str) -> ConnectionPool:
    """Apply the schema (the vector type must exist first), then open a pool that knows the type."""
    with psycopg.connect(database_url, autocommit=True) as conn:
        apply_schema(conn)
    return ConnectionPool(database_url, min_size=1, max_size=4, configure=register_vector, open=True)


def open_search_pool(database_url: str, timeout: float = 2.0) -> ConnectionPool:
    """The API's pool. It neither applies the schema nor waits for the database, so the app
    starts while Postgres is down and starts finding results once it is up; the pool keeps
    reconnecting in the background. A request waits at most `timeout` seconds for a
    connection (the pool default is 30) before retrieval gives up for that request.
    `check` replaces connections that died with a database restart before handing them out."""
    return ConnectionPool(
        database_url, min_size=1, max_size=4, configure=register_vector,
        check=ConnectionPool.check_connection, timeout=timeout,
        kwargs={"connect_timeout": 5}, open=True,
    )


def _document_params(meta: DocMeta, etag: str, status: str, error: str | None) -> dict:
    return {
        "s3_key": meta.key, "etag": etag, "title": meta.title, "format": meta.format,
        "department": meta.department, "allowed_groups": meta.allowed_groups,
        "sensitivity": meta.sensitivity, "version_date": meta.version_date,
        "source_url": meta.source_url, "status": status, "last_error": error,
    }


class PgStore:
    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    def indexed_documents(self) -> dict[str, IndexedDocument]:
        with self._pool.connection() as conn:
            rows = conn.execute(INDEXED_DOCUMENTS).fetchall()
        return {
            key: IndexedDocument(etag, DocMeta(key, title, fmt, department, list(groups), sensitivity, version_date, url))
            for key, etag, title, fmt, department, groups, sensitivity, version_date, url in rows
        }

    def replace_document(self, meta: DocMeta, etag: str, chunks: list[Chunk], embeddings: list[list[float]]) -> None:
        with self._pool.connection() as conn, conn.transaction():
            (doc_id,) = conn.execute(UPSERT_DOCUMENT, _document_params(meta, etag, "indexed", None)).fetchone()
            conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))
            with conn.cursor() as cur:
                cur.executemany(INSERT_CHUNK, [
                    (doc_id, c.index, c.content, c.heading, np.asarray(e, dtype=np.float32),
                     meta.allowed_groups, meta.sensitivity)
                    for c, e in zip(chunks, embeddings, strict=True)
                ])

    def mark_failed(self, meta: DocMeta, etag: str, error: str) -> None:
        with self._pool.connection() as conn, conn.transaction():
            (doc_id,) = conn.execute(UPSERT_DOCUMENT, _document_params(meta, etag, "failed", error)).fetchone()
            conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc_id,))

    def delete_missing(self, keep_keys: set[str]) -> int:
        with self._pool.connection() as conn:
            cur = conn.execute("DELETE FROM documents WHERE NOT (s3_key = ANY(%s))", (list(keep_keys),))
            return cur.rowcount

    def search(self, query_embedding: list[float], k: int) -> list[Hit]:
        params = {"query": np.asarray(query_embedding, dtype=np.float32), "k": k}
        with self._pool.connection() as conn:
            rows = conn.execute(SEARCH_SQL, params).fetchall()
        return [Hit(title, key, index, float(distance), content) for title, key, index, distance, content in rows]
