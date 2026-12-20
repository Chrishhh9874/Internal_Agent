"""Online retrieval: embed the question, return the k nearest chunks."""

from src.rag.embedder import Embedder
from src.rag.store import Hit, Store


class Retriever:
    def __init__(self, embedder: Embedder, store: Store, k: int) -> None:
        self._embedder = embedder
        self._store = store
        self._k = k

    def search(self, message: str) -> list[Hit]:
        """The k chunks closest to the message, nearest first. Errors propagate to the caller."""
        return self._store.search(self._embedder.embed_query(message), self._k)
