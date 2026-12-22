import json
from datetime import date

from src.rag.manifest import DocMeta, load_manifest, meta_for
from src.rag.sources import LocalFolderSource

MANIFEST = {
    "all/refund-policy-2025.pdf": {
        "title": "Refund Policy (effective 2025-07-01)",
        "allowed_groups": ["all"],
        "sensitivity": "internal",
        "version_date": "2025-07-01",
        "source_url": None,
    }
}


def test_meta_for_uses_manifest_values():
    assert meta_for("all/refund-policy-2025.pdf", MANIFEST) == DocMeta(
        key="all/refund-policy-2025.pdf",
        title="Refund Policy (effective 2025-07-01)",
        format="pdf",
        department="all",
        allowed_groups=["all"],
        sensitivity="internal",
        version_date=date(2025, 7, 1),
        source_url=None,
    )


def test_meta_for_defaults_for_missing_key():
    meta = meta_for("support/new-notes.txt", MANIFEST)
    assert (meta.title, meta.department, meta.allowed_groups, meta.sensitivity) == (
        "new-notes", "support", ["support"], "internal"
    )
    assert meta.version_date is None and meta.source_url is None


def test_gitlab_pages_get_their_prefix_as_department():
    assert meta_for("gitlab-handbook/workflows--ticket_triage.md", {}).department == "gitlab-handbook"


def test_load_manifest_reads_the_root_file(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(MANIFEST))
    assert load_manifest(LocalFolderSource(tmp_path)) == MANIFEST


def test_missing_manifest_gives_empty(tmp_path):
    assert load_manifest(LocalFolderSource(tmp_path)) == {}
