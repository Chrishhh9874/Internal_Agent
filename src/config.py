"""Settings from environment variables. Nothing secret lives in the repo."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str | None
    raw_docs_source: str | None
    aws_region: str
    top_k: int
    embedding_model: str
    embedding_cache_dir: str | None


def load_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL") or None,
        raw_docs_source=os.getenv("RAW_DOCS_SOURCE") or None,
        aws_region=os.getenv("AWS_REGION", "us-east-2"),
        top_k=int(os.getenv("TOP_K", "5")),
        embedding_model=os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        embedding_cache_dir=os.getenv("EMBEDDING_CACHE_DIR") or None,
    )
