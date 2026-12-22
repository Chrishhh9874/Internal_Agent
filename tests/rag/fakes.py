"""Test doubles for the RAG interfaces."""

import hashlib
import math


class FakeEmbedder:
    """Deterministic bag-of-words vectors: texts sharing words are close."""

    dim = 384

    def __init__(self) -> None:
        self.calls = 0

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for word in text.lower().split():
            slot = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim
            vec[slot] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


class InMemoryStore:
    """Store double: keeps documents and chunks in dicts, searches by dot product."""

    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.chunks: dict[str, list] = {}

    def indexed_documents(self):
        from src.rag.store import IndexedDocument

        return {k: IndexedDocument(d["etag"], d["meta"]) for k, d in self.docs.items() if d["status"] == "indexed"}

    def replace_document(self, meta, etag, chunks, embeddings) -> None:
        self.docs[meta.key] = {"meta": meta, "etag": etag, "status": "indexed", "error": None}
        self.chunks[meta.key] = list(zip(chunks, embeddings))

    def mark_failed(self, meta, etag, error) -> None:
        self.docs[meta.key] = {"meta": meta, "etag": etag, "status": "failed", "error": error}
        self.chunks.pop(meta.key, None)

    def delete_missing(self, keep_keys: set[str]) -> int:
        gone = [k for k in self.docs if k not in keep_keys]
        for k in gone:
            self.docs.pop(k)
            self.chunks.pop(k, None)
        return len(gone)

    def search(self, query_embedding, k):
        from src.rag.store import Hit

        scored = [
            Hit(self.docs[key]["meta"].title, key, chunk.index,
                1.0 - sum(a * b for a, b in zip(query_embedding, emb)), chunk.content)
            for key, pairs in self.chunks.items()
            for chunk, emb in pairs
        ]
        return sorted(scored, key=lambda h: h.distance)[:k]
