from src.rag.chunker import Chunk, chunk_text


def words(n: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


def test_short_text_is_one_chunk():
    assert chunk_text("Refunds within 14 days.") == [Chunk(0, "Refunds within 14 days.", None)]


def test_empty_text_gives_no_chunks():
    assert chunk_text("  \n\n ") == []


def test_long_text_respects_max_words():
    chunks = chunk_text(words(1000))
    assert len(chunks) > 3
    assert all(len(c.content.split()) <= 300 for c in chunks)


def test_chunks_overlap():
    chunks = chunk_text(words(700))
    assert chunks[1].content.split()[:50] == chunks[0].content.split()[-50:]


def test_indexes_are_sequential_from_zero():
    assert [c.index for c in chunk_text(words(1000))] == list(range(len(chunk_text(words(1000)))))


def test_breaks_at_paragraph_boundary():
    text = words(200, "a") + "\n\n" + words(200, "b")
    first = chunk_text(text)[0].content.split()
    assert first == words(200, "a").split()


def test_heading_is_carried():
    chunks = chunk_text("# Refund Policy\n\n" + words(400) + "\n\n## After day 90\n\n" + words(250, "x"))
    assert chunks[0].heading == "Refund Policy"
    assert chunks[-1].heading == "After day 90"
