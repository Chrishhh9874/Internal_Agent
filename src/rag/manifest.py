"""Per-document metadata from manifest.json, with defaults for unlisted keys."""

import json
from dataclasses import dataclass
from datetime import date

from src.rag.loaders import format_of
from src.rag.sources import MANIFEST_KEY, Source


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
    entry = manifest.get(key, {})
    department = key.split("/", 1)[0] if "/" in key else "all"
    name = key.rsplit("/", 1)[-1]
    version = entry.get("version_date")
    return DocMeta(
        key=key,
        title=entry.get("title") or name.rsplit(".", 1)[0],
        format=format_of(key),
        department=department,
        allowed_groups=list(entry.get("allowed_groups") or [department]),
        sensitivity=entry.get("sensitivity") or "internal",
        version_date=date.fromisoformat(version) if version else None,
        source_url=entry.get("source_url"),
    )
