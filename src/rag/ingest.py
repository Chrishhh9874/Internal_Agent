"""The daily ingestion job: sync documents from the source into the store.

Run:  python -m src.rag.ingest   (reads RAW_DOCS_SOURCE and DATABASE_URL)
"""

import logging
import sys
from dataclasses import dataclass

from src.rag.chunker import chunk_text
from src.rag.embedder import Embedder
from src.rag.loaders import LoadError, load_text
from src.rag.manifest import ManifestError, load_manifest, meta_for
from src.rag.sources import Source
from src.rag.store import IndexedDocument, Store

log = logging.getLogger(__name__)


class EmptySourceError(RuntimeError):
    """The source listed no documents, so the run stops before deleting the whole index."""


@dataclass
class SyncReport:
    added: int = 0
    updated: int = 0
    deleted: int = 0
    skipped: int = 0
    failed: int = 0


def sync(source: Source, store: Store, embedder: Embedder) -> SyncReport:
    report = SyncReport()
    manifest = load_manifest(source)
    objects = source.list_objects()
    if not objects:
        # Most likely a wrong RAW_DOCS_SOURCE; deleting every document would empty search without a trace.
        raise EmptySourceError("the source listed no documents; check RAW_DOCS_SOURCE")
    indexed = store.indexed_documents()

    for obj in objects:
        try:
            meta = meta_for(obj.key, manifest)
        except ManifestError as err:
            # Record the failure with default metadata, which passes the database CHECK.
            # Marking it failed also drops its chunks, so a typo never leaves the
            # document searchable at its old, possibly looser, level.
            log.warning("skipped %s: bad manifest entry: %s", obj.key, err)
            store.mark_failed(meta_for(obj.key, {}), obj.etag, f"bad manifest entry: {err}")
            report.failed += 1
            continue
        # Skip only if neither the file nor its manifest entry changed: a new
        # sensitivity or group list must reach the document and its chunks.
        if indexed.get(obj.key) == IndexedDocument(obj.etag, meta):
            report.skipped += 1
            continue
        try:
            chunks = chunk_text(load_text(source.read(obj.key), meta.format))
            if not chunks:
                raise LoadError("no text to index")
            embeddings = embedder.embed_documents([c.content for c in chunks])
            store.replace_document(meta, obj.etag, chunks, embeddings)
        except LoadError as err:
            log.warning("skipped %s: %s", obj.key, err)
            store.mark_failed(meta, obj.etag, str(err))
            report.failed += 1
            continue
        except Exception as err:  # one bad document must not stop the run
            log.exception("failed %s", obj.key)
            store.mark_failed(meta, obj.etag, f"{type(err).__name__}: {err}")
            report.failed += 1
            continue
        if obj.key in indexed:
            report.updated += 1
        else:
            report.added += 1

    report.deleted = store.delete_missing({obj.key for obj in objects})
    return report


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    from src.config import load_settings
    from src.rag.embedder import FastEmbedEmbedder
    from src.rag.pg_store import PgStore, open_pool
    from src.rag.sources import source_from_env

    settings = load_settings()
    if not settings.raw_docs_source or not settings.database_url:
        log.error("RAW_DOCS_SOURCE and DATABASE_URL must be set")
        return 1
    try:
        source = source_from_env(settings.raw_docs_source, region=settings.aws_region)
        embedder = FastEmbedEmbedder(settings.embedding_model, settings.embedding_cache_dir)
        pool = open_pool(settings.database_url)
    except Exception:
        log.exception("ingest could not start")
        return 1
    with pool:
        report = sync(source, PgStore(pool), embedder)
    log.info(
        "sync done: added=%d updated=%d deleted=%d skipped=%d failed=%d",
        report.added, report.updated, report.deleted, report.skipped, report.failed,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
