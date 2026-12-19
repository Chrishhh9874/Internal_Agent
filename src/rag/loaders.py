"""Turn raw document bytes into plain text, one loader per file format.

Adding a format means adding one function to LOADERS. Headings come out as
Markdown "# " lines so the chunker can carry them as chunk metadata.
"""

import io
import re
from collections.abc import Callable

from docx import Document
from docx.table import Table
from pypdf import PdfReader
from pypdf.errors import PdfReadError

FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)


class LoadError(Exception):
    """The file could not be turned into text."""


class UnsupportedFormat(LoadError):
    """No loader exists for this file format."""


def format_of(key: str) -> str:
    return key.rsplit(".", 1)[-1].lower() if "." in key else ""


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _load_txt(data: bytes) -> str:
    return _decode(data)


def _load_md(data: bytes) -> str:
    return FRONT_MATTER.sub("", _decode(data), count=1)


def _load_pdf(data: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
    except (PdfReadError, ValueError, OSError) as err:
        raise LoadError(f"unreadable pdf: {err}") from err
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if not text:
        raise LoadError("no text layer in pdf (scanned pages need OCR, which v1 does not do)")
    return text


def _load_docx(data: bytes) -> str:
    try:
        document = Document(io.BytesIO(data))
    except Exception as err:  # python-docx raises several unrelated types for a bad file
        raise LoadError(f"unreadable docx: {err}") from err
    lines = []
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                lines.append(" | ".join(cell.text.strip() for cell in row.cells))
        elif block.text.strip():
            is_heading = block.style is not None and block.style.name.startswith(("Heading", "Title"))
            lines.append(f"# {block.text.strip()}" if is_heading else block.text)
    return "\n\n".join(lines)


LOADERS: dict[str, Callable[[bytes], str]] = {
    "txt": _load_txt,
    "md": _load_md,
    "pdf": _load_pdf,
    "docx": _load_docx,
}
SUPPORTED_FORMATS = frozenset(LOADERS)


def load_text(data: bytes, fmt: str) -> str:
    loader = LOADERS.get(fmt)
    if loader is None:
        raise UnsupportedFormat(f"no loader for .{fmt} files")
    if not data.strip():
        raise LoadError("empty file")
    text = loader(data)
    if not text.strip():
        raise LoadError("no text after loading")
    return text
