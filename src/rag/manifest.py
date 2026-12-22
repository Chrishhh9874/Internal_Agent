"""Per-document metadata from manifest.json, with defaults for unlisted keys."""

import json
from dataclasses import dataclass
from datetime import date

from src.rag.loaders import format_of
from src.rag.sources import MANIFEST_KEY, Source


# Keep in sync with the CHECK on documents.sensitivity in src/db/schema.sql.
SENSITIVITY_LEVELS = ("public", "internal", "confidential")


class ManifestError(ValueError):
    """A manifest entry with a value the index cannot store."""


@dataclass(frozen=True)
class DocMeta:
    key: str
    title: str
    format: str
    department: str
    allowed_groups: list[str]
    sensitivity: str
    version_date: date | None
    source_url: str | None


def load_manifest(source: Source) -> dict[str, dict]:
    try:
        return json.loads(source.read(MANIFEST_KEY))
    except FileNotFoundError:
        return {}


def meta_for(key: str, manifest: dict[str, dict]) -> DocMeta:
    """Metadata for one key; raises ManifestError if its entry has a value the index cannot store."""
    entry = manifest.get(key, {})
    department = key.split("/", 1)[0] if "/" in key else "all"
    name = key.rsplit("/", 1)[-1]
    groups = entry.get("allowed_groups") or [department]
    if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
        raise ManifestError(f"allowed_groups must be a list of strings, got {groups!r}")
    sensitivity = entry.get("sensitivity") or "internal"
    if sensitivity not in SENSITIVITY_LEVELS:
        raise ManifestError(f"unknown sensitivity {sensitivity!r}, expected one of {SENSITIVITY_LEVELS}")
    version = entry.get("version_date")
    try:
        version_date = date.fromisoformat(version) if version else None
    except (TypeError, ValueError) as err:
        raise ManifestError(f"version_date must be YYYY-MM-DD, got {version!r}") from err
    return DocMeta(
        key=key,
        title=entry.get("title") or name.rsplit(".", 1)[0],
        format=format_of(key),
        department=department,
        allowed_groups=list(groups),
        sensitivity=sensitivity,
        version_date=version_date,
        source_url=entry.get("source_url"),
    )
