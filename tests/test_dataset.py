"""Consistency checks for the sample dataset under data/.

The dataset is uploaded to S3 as-is, so a file without a manifest entry,
a manifest entry without a file, or a question pointing at a missing
document would only show up later as a confusing ingest or eval result.
"""

import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
SAMPLE = DATA / "sample"
SOURCES = DATA / "sample-src"
MANIFEST = SAMPLE / "manifest.json"
QUESTIONS = DATA / "eval" / "questions.json"

PLANTED_TAGS = {"version", "negation", "error-code", "pii", "gitlab-overlap"}
SENSITIVITY_LEVELS = {"public", "internal", "confidential"}


def sample_keys() -> set[str]:
    return {
        p.relative_to(SAMPLE).as_posix()
        for p in SAMPLE.rglob("*")
        if p.is_file() and p.name != "manifest.json"
    }


def manifest() -> dict:
    return json.loads(MANIFEST.read_text())


def questions() -> list[dict]:
    return json.loads(QUESTIONS.read_text())


def test_every_sample_file_is_in_the_manifest():
    assert sample_keys() - manifest().keys() == set()


def test_every_manifest_key_exists():
    assert manifest().keys() - sample_keys() == set()


def test_manifest_entries_have_the_contract_fields():
    for key, entry in manifest().items():
        assert set(entry) == {"title", "allowed_groups", "sensitivity", "version_date", "source_url"}, key
        assert entry["sensitivity"] in SENSITIVITY_LEVELS, key
        assert entry["allowed_groups"], key


def test_only_customer_facing_documents_are_public():
    public = {key for key, entry in manifest().items() if entry["sensitivity"] == "public"}
    assert public == {"all/customer-faq.md", "all/service-terms.pdf"}


def test_all_four_formats_are_present():
    assert {key.rsplit(".", 1)[1] for key in sample_keys()} == {"pdf", "docx", "md", "txt"}


def test_questions_reference_existing_keys():
    known = manifest().keys()
    for q in questions():
        for key in q["expected_keys"]:
            if key.startswith("gitlab-handbook/"):
                continue
            assert key in known, (q["id"], key)


def test_planted_cases_are_covered():
    counts = {tag: 0 for tag in PLANTED_TAGS}
    for q in questions():
        for tag in q["tags"]:
            if tag in counts:
                counts[tag] += 1
    assert all(n >= 2 for n in counts.values()), counts
    assert counts["gitlab-overlap"] >= 4, counts


def test_sample_sources_are_ascii():
    paths = list(SOURCES.rglob("*.md"))
    assert len(paths) >= 19  # one source per sample document
    for path in paths:
        path.read_bytes().decode("ascii")  # raises UnicodeDecodeError on curly quotes, em dashes, etc.
