import io

import pytest
from docx import Document
from fpdf import FPDF

from src.rag.loaders import LoadError, UnsupportedFormat, format_of, load_text


def make_pdf(text: str | None) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    if text is not None:
        pdf.set_font("Helvetica", size=11)
        pdf.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def make_docx(build) -> bytes:
    doc = Document()
    build(doc)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_format_of_is_lowercase_extension():
    assert format_of("support/Refund-SOP.DOCX") == "docx"


def test_txt_and_md_return_their_text():
    assert load_text(b"Hello\nWorld", "txt") == "Hello\nWorld"
    assert load_text(b"# Title\n\nBody", "md") == "# Title\n\nBody"


def test_md_strips_front_matter():
    assert load_text(b"---\ntitle: x\n---\nBody", "md") == "Body"


def test_pdf_returns_page_text():
    assert "Refunds within 14 days" in load_text(make_pdf("Refunds within 14 days"), "pdf")


def test_docx_returns_paragraphs_in_order():
    data = make_docx(lambda d: (d.add_paragraph("first"), d.add_paragraph("second")))
    text = load_text(data, "docx")
    assert text.index("first") < text.index("second")


def test_docx_headings_become_markdown_headings():
    data = make_docx(lambda d: (d.add_heading("Approval", level=2), d.add_paragraph("Body")))
    assert "# Approval" in load_text(data, "docx").splitlines()


def test_docx_tables_are_read():
    def build(d):
        table = d.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Team Lead"
        table.cell(0, 1).text = "$62,000 to $72,000"

    assert "Team Lead | $62,000 to $72,000" in load_text(make_docx(build), "docx")


def test_unknown_format_raises_unsupported():
    with pytest.raises(UnsupportedFormat):
        load_text(b"x", "xlsx")


def test_pdf_without_text_raises_load_error():
    with pytest.raises(LoadError, match="no text"):
        load_text(make_pdf(None), "pdf")


def test_empty_file_raises_load_error():
    with pytest.raises(LoadError):
        load_text(b"", "txt")


def test_corrupt_pdf_raises_load_error():
    with pytest.raises(LoadError):
        load_text(b"not really a pdf", "pdf")
