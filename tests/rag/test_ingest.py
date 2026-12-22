import json

import pytest

from src.rag.ingest import EmptySourceError, SyncReport, sync
from src.rag.sources import LocalFolderSource
from tests.rag.fakes import FakeEmbedder, InMemoryStore


def make_folder(tmp_path, files: dict[str, bytes]):
    for key, data in files.items():
        path = tmp_path / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return LocalFolderSource(tmp_path)


FILES = {
    "all/refunds.txt": b"Full refund within 14 days of the start date.",
    "support/escalation.md": b"# Escalation\n\nEscalate to the team lead within 24 hours.",
}


def test_first_run_adds_every_supported_file(tmp_path):
    store = InMemoryStore()
    report = sync(make_folder(tmp_path, FILES), store, FakeEmbedder())
    assert report == SyncReport(added=2, updated=0, deleted=0, skipped=0, failed=0)
    assert set(store.indexed_documents()) == set(FILES)


def test_second_run_skips_unchanged(tmp_path):
    source, store, embedder = make_folder(tmp_path, FILES), InMemoryStore(), FakeEmbedder()
    sync(source, store, embedder)
    calls = embedder.calls
    report = sync(source, store, embedder)
    assert report == SyncReport(added=0, updated=0, deleted=0, skipped=2, failed=0)
    assert embedder.calls == calls  # nothing re-embedded


def test_changed_file_replaces_chunks(tmp_path):
    source, store = make_folder(tmp_path, FILES), InMemoryStore()
    sync(source, store, FakeEmbedder())
    (tmp_path / "all/refunds.txt").write_bytes(b"Full refund within 30 days. " * 200)
    report = sync(source, store, FakeEmbedder())
    assert report.updated == 1 and report.skipped == 1
    indexes = [c.index for c, _ in store.chunks["all/refunds.txt"]]
    assert indexes == list(range(len(indexes)))  # no duplicates left over


def test_deleted_file_is_removed(tmp_path):
    source, store = make_folder(tmp_path, FILES), InMemoryStore()
    sync(source, store, FakeEmbedder())
    (tmp_path / "support/escalation.md").unlink()
    report = sync(source, store, FakeEmbedder())
    assert report.deleted == 1
    assert "support/escalation.md" not in store.docs


def test_bad_file_is_marked_failed_and_run_continues(tmp_path):
    files = dict(FILES, **{"finance/budget.xlsx": b"PK\x03\x04", "all/empty.pdf": b""})
    store = InMemoryStore()
    report = sync(make_folder(tmp_path, files), store, FakeEmbedder())
    assert report.added == 2 and report.failed == 2
    assert store.docs["finance/budget.xlsx"]["status"] == "failed"
    assert "no loader" in store.docs["finance/budget.xlsx"]["error"]


def test_failed_file_is_retried_next_run(tmp_path):
    source, store = make_folder(tmp_path, {"all/empty.txt": b""}), InMemoryStore()
    sync(source, store, FakeEmbedder())
    (tmp_path / "all/empty.txt").write_bytes(b"Now it has text.")
    assert sync(source, store, FakeEmbedder()).added == 1


def test_manifest_metadata_reaches_the_store(tmp_path):
    files = dict(FILES, **{"manifest.json": json.dumps({"all/refunds.txt": {
        "title": "Refund Policy", "allowed_groups": ["all"], "sensitivity": "internal",
        "version_date": "2025-07-01", "source_url": None}}).encode()})
    store = InMemoryStore()
    sync(make_folder(tmp_path, files), store, FakeEmbedder())
    assert store.docs["all/refunds.txt"]["meta"].title == "Refund Policy"
    assert "manifest.json" not in store.docs


def manifest_with(sensitivity: str) -> bytes:
    return json.dumps({"all/refunds.txt": {
        "title": "Refund Policy", "allowed_groups": ["all"], "sensitivity": sensitivity,
        "version_date": None, "source_url": None}}).encode()


def test_a_manifest_only_change_updates_the_document(tmp_path):
    source, store = make_folder(tmp_path, dict(FILES, **{"manifest.json": manifest_with("public")})), InMemoryStore()
    sync(source, store, FakeEmbedder())
    (tmp_path / "manifest.json").write_bytes(manifest_with("confidential"))  # the file itself is unchanged
    report = sync(source, store, FakeEmbedder())
    assert report == SyncReport(added=0, updated=1, deleted=0, skipped=1, failed=0)
    assert store.indexed_documents()["all/refunds.txt"].meta.sensitivity == "confidential"


def test_a_bad_manifest_entry_fails_only_that_document(tmp_path):
    bad = json.dumps({"all/refunds.txt": {"version_date": "2025/07/01"}}).encode()
    store = InMemoryStore()
    report = sync(make_folder(tmp_path, dict(FILES, **{"manifest.json": bad})), store, FakeEmbedder())
    assert report == SyncReport(added=1, updated=0, deleted=0, skipped=0, failed=1)
    assert store.docs["all/refunds.txt"]["status"] == "failed"
    assert "manifest" in store.docs["all/refunds.txt"]["error"]


def test_a_bad_sensitivity_takes_the_document_out_of_search(tmp_path):
    source, store = make_folder(tmp_path, dict(FILES, **{"manifest.json": manifest_with("public")})), InMemoryStore()
    sync(source, store, FakeEmbedder())
    (tmp_path / "manifest.json").write_bytes(manifest_with("Confidential"))  # a typo while tightening the level
    report = sync(source, store, FakeEmbedder())
    assert report.failed == 1
    assert "all/refunds.txt" not in store.chunks  # fails closed: not served at the old, looser level
    assert store.docs["all/refunds.txt"]["meta"].sensitivity == "internal"  # the failed row passes the DB CHECK


def test_an_empty_listing_does_not_wipe_the_index(tmp_path):
    store = InMemoryStore()
    sync(make_folder(tmp_path / "docs", FILES), store, FakeEmbedder())
    (tmp_path / "empty").mkdir()  # e.g. a typo in RAW_DOCS_SOURCE
    with pytest.raises(EmptySourceError):
        sync(LocalFolderSource(tmp_path / "empty"), store, FakeEmbedder())
    assert set(store.indexed_documents()) == set(FILES)
