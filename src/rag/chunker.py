"""Split document text into overlapping chunks for embedding.

Words stand in for tokens (300 words is roughly 400 tokens). Paragraphs are
packed whole while they fit; a paragraph longer than a chunk is split by
words. Each chunk after the first starts with the last overlap_words words
of the previous one. A Markdown heading line becomes the heading of the
chunks that follow it.
"""

from dataclasses import dataclass

MAX_WORDS = 300
OVERLAP_WORDS = 50


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    heading: str | None


def _paragraphs(text: str) -> list[tuple[str | None, list[str]]]:
    units, heading = [], None
    for para in text.split("\n\n"):
        stripped = para.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip() or heading
        units.append((heading, stripped.split()))
    return units


def without_overlap(content: str, index: int, overlap_words: int = OVERLAP_WORDS) -> str:
    """The text a chunk adds after the words it repeats from the chunk before.

    Exact when the previous chunk had at least overlap_words words; after a
    shorter chunk a few of this chunk's own words are dropped too.
    """
    if index == 0:
        return content
    return " ".join(content.split()[overlap_words:]) or content


def chunk_text(text: str, max_words: int = MAX_WORDS, overlap_words: int = OVERLAP_WORDS) -> list[Chunk]:
    chunks: list[Chunk] = []
    current: list[str] = []
    new_words = 0  # words in `current` that are not overlap from the previous chunk
    heading: str | None = None

    def emit() -> None:
        nonlocal current, new_words
        chunks.append(Chunk(len(chunks), " ".join(current), heading))
        current = current[-overlap_words:]
        new_words = 0

    for para_heading, words in _paragraphs(text):
        if new_words and len(current) + len(words) > max_words:
            emit()
        if not new_words:
            heading = para_heading
        for word in words:
            if len(current) >= max_words:
                emit()
                heading = para_heading
            current.append(word)
            new_words += 1
    if new_words:
        emit()
    return chunks
