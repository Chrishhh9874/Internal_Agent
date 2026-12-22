"""PgStore against a real pgvector database.

Runs only when TEST_DATABASE_URL points at a throwaway database; every test
empties the tables first.
"""

import os
from datetime import date

import pytest

from src.rag.chunker import Chunk
from src.rag.manifest import DocMeta
from src.rag.store import IndexedDocument
from tests.rag.fakes import FakeEmbedder

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.db,
    pytest.mark.skipif(not URL, reason="set TEST_DATABASE_URL to a throwaway pgvector database"),
]


def meta(key: str, sensitivity: str = "internal") -> DocMeta:
    return DocMeta(key, f"Title of {key}", "txt", key.split("/")[0], ["support"], sensitivity, date(2025, 7, 1), None)


@pytest.fixture
def store():
    from src.db import apply_schema
    from src.rag.pg_store import PgStore, open_pool

    pool = open_pool(URL)
    with pool.connection() as conn:
        apply_schema(conn)  # idempotent: open_pool already applied it once
        conn.execute("TRUNCATE documents CASCADE")
    yield PgStore(pool)
    pool.close()


def chunks_for(texts):
    return [Chunk(i, t, None) for i, t in enumerate(texts)], FakeEmbedder().embed_documents(texts)


def test_replace_then_search_finds_the_chunk_first(store):
    chunks, embs = chunks_for(["full refund within 14 days", "escalate to the team lead"])
    store.replace_document(meta("all/refunds.txt"), "e1", chunks, embs)
    [top, *_] = store.search(FakeEmbedder().embed_query("escalate to the team lead"), k=2)
    assert (top.s3_key, top.chunk_index, top.title) == ("all/refunds.txt", 1, "Title of all/refunds.txt")
    assert top.distance == pytest.approx(0.0, abs=1e-5)


def test_search_respects_k(store):
    chunks, embs = chunks_for([f"chunk number {i}" for i in range(6)])
    store.replace_document(meta("all/many.txt"), "e1", chunks, embs)
    assert len(store.search(FakeEmbedder().embed_query("chunk"), k=3)) == 3


def test_replacing_twice_leaves_one_copy(store):
    chunks, embs = chunks_for(["a b c", "d e f"])
    store.replace_document(meta("all/x.txt"), "e1", chunks, embs)
    store.replace_document(meta("all/x.txt"), "e2", chunks, embs)
    assert {k: d.etag for k, d in store.indexed_documents().items()} == {"all/x.txt": "e2"}
    assert len(store.search(FakeEmbedder().embed_query("a b c"), k=10)) == 2


def test_delete_missing_cascades_to_chunks(store):
    for key in ("all/keep.txt", "all/gone.txt"):
        store.replace_document(meta(key), "e1", *chunks_for([f"text of {key}"]))
    assert store.delete_missing({"all/keep.txt"}) == 1
    assert [h.s3_key for h in store.search(FakeEmbedder().embed_query("text"), k=10)] == ["all/keep.txt"]


def test_mark_failed_hides_the_document(store):
    store.replace_document(meta("all/x.txt"), "e1", *chunks_for(["some text"]))
    store.mark_failed(meta("all/x.txt"), "e2", "no text layer")
    assert store.indexed_documents() == {}
    assert store.search(FakeEmbedder().embed_query("some text"), k=5) == []


@pytest.mark.parametrize("level", ["public", "internal", "confidential"])
def test_every_sensitivity_level_is_stored(store, level):
    store.replace_document(meta("all/x.txt", level), "e1", *chunks_for(["some text"]))
    assert store.indexed_documents()["all/x.txt"].meta.sensitivity == level


def test_an_unknown_sensitivity_level_is_rejected(store):
    import psycopg

    with pytest.raises(psycopg.errors.CheckViolation):
        store.replace_document(meta("all/x.txt", "restricted"), "e1", *chunks_for(["some text"]))


@pytest.mark.parametrize("version_date, source_url", [(date(2025, 7, 1), "https://example.com/x"), (None, None)])
def test_indexed_documents_returns_what_was_stored(store, version_date, source_url):
    stored = DocMeta("all/x.txt", "Refunds", "txt", "all", ["all", "support"], "public", version_date, source_url)
    store.replace_document(stored, "e1", *chunks_for(["some text"]))
    assert store.indexed_documents() == {"all/x.txt": IndexedDocument("e1", stored)}


def test_the_search_pool_serves_searches(store):
    # The API's pool: no schema step, vectors still registered on every connection.
    from src.rag.pg_store import PgStore, open_search_pool

    chunks, embs = chunks_for(["full refund within 14 days"])
    store.replace_document(meta("all/refunds.txt"), "e1", chunks, embs)

    pool = open_search_pool(URL)
    try:
        [top] = PgStore(pool).search(FakeEmbedder().embed_query("full refund within 14 days"), k=1)
    finally:
        pool.close()
    assert top.s3_key == "all/refunds.txt"
