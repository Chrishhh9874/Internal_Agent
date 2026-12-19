import math
import os

import pytest

from tests.rag.fakes import FakeEmbedder

slow = pytest.mark.skipif(os.getenv("RUN_SLOW") != "1", reason="loads the real model; set RUN_SLOW=1")


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def test_fake_embedder_is_deterministic():
    fake = FakeEmbedder()
    assert fake.embed_query("refund policy") == fake.embed_query("refund policy")
    assert fake.embed_query("refund policy") != fake.embed_query("holiday schedule")


@slow
@pytest.mark.slow
def test_fastembed_returns_384_normalized_floats():
    from src.rag.embedder import FastEmbedEmbedder

    embedder = FastEmbedEmbedder("BAAI/bge-small-en-v1.5", cache_dir=None)
    [vec] = embedder.embed_documents(["Refunds within 14 days of the start date."])
    assert embedder.dim == 384
    assert len(vec) == 384
    assert all(isinstance(x, float) for x in vec)
    assert math.isclose(math.sqrt(dot(vec, vec)), 1.0, rel_tol=1e-3)


@slow
@pytest.mark.slow
def test_related_sentences_are_closer():
    from src.rag.embedder import FastEmbedEmbedder

    embedder = FastEmbedEmbedder("BAAI/bge-small-en-v1.5", cache_dir=None)
    query = embedder.embed_query("How do I get a refund?")
    refund, holiday = embedder.embed_documents(["Refund policy", "Office holiday schedule"])
    assert dot(query, refund) > dot(query, holiday)
