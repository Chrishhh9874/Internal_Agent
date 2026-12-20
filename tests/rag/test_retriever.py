from src.rag.retriever import Retriever
from src.rag.store import Hit
from tests.rag.fakes import FakeEmbedder


class RecordingStore:
    """Returns canned hits and records what it was asked for."""

    def __init__(self, hits: list[Hit]) -> None:
        self.hits = hits
        self.calls: list[tuple[list[float], int]] = []

    def search(self, query_embedding: list[float], k: int) -> list[Hit]:
        self.calls.append((query_embedding, k))
        return self.hits[:k]


def hit(key: str, distance: float) -> Hit:
    return Hit(title=key, s3_key=key, chunk_index=0, distance=distance, content=f"text of {key}")


def test_search_embeds_the_message_and_asks_the_store_for_k_hits():
    embedder = FakeEmbedder()
    store = RecordingStore([hit("a.md", 0.1), hit("b.md", 0.2), hit("c.md", 0.3)])
    retriever = Retriever(embedder, store, k=2)

    hits = retriever.search("refund on day 45")

    assert store.calls == [(embedder.embed_query("refund on day 45"), 2)]
    assert hits == [hit("a.md", 0.1), hit("b.md", 0.2)]
