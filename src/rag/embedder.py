"""Embedding models behind one small interface.

v1 runs the model in-process on CPU. Moving it to a model server later means
another Embedder implementation; with the same model the vectors are the
same, so nothing needs re-indexing.
"""

import math
from typing import Protocol


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _normalize(vec) -> list[float]:
    values = [float(x) for x in vec]
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]


class FastEmbedEmbedder:
    """bge-small-en-v1.5 (384 dimensions) through fastembed's ONNX runtime, no PyTorch."""

    dim = 384

    def __init__(self, model_name: str, cache_dir: str | None) -> None:
        from fastembed import TextEmbedding  # imported here so tests without the model stay fast

        self._model = TextEmbedding(model_name=model_name, cache_dir=cache_dir)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [_normalize(v) for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]
