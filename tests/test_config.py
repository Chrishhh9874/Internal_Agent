from src.config import load_settings


def test_defaults(monkeypatch):
    for name in ("DATABASE_URL", "RAW_DOCS_SOURCE", "AWS_REGION", "TOP_K", "EMBEDDING_MODEL", "EMBEDDING_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)
    s = load_settings()
    assert (s.database_url, s.raw_docs_source, s.aws_region, s.top_k) == (None, None, "us-east-2", 5)
    assert (s.embedding_model, s.embedding_cache_dir) == ("BAAI/bge-small-en-v1.5", None)


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("TOP_K", "8")
    monkeypatch.setenv("RAW_DOCS_SOURCE", "s3://bucket")
    s = load_settings()
    assert (s.top_k, s.raw_docs_source) == (8, "s3://bucket")
