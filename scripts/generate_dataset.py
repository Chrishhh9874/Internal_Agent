"""Render the Northbridge Learning sample dataset.

Reads the Markdown sources in data/sample-src/ and writes each document to
data/sample/ in the format its key names (PDF, DOCX, TXT or Markdown), plus
data/sample/manifest.json with the metadata the ingestion job reads.

Run from the repo root:  python scripts/generate_dataset.py
Needs the dev dependencies (fpdf2, python-docx).
"""

import json
import shutil
from pathlib import Path

from docx import Document
from fpdf import FPDF

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "data" / "sample-src"
OUT = ROOT / "data" / "sample"

# key, title, allowed groups, sensitivity, version date
DOCS = [
    ("all/service-terms.pdf", "Service Terms", ["all"], "internal", "2025-07-01"),
    ("all/refund-policy-2025.pdf", "Refund Policy (effective 2025-07-01)", ["all"], "internal", "2025-07-01"),
    ("all/refund-policy-2024.pdf", "Refund Policy (effective 2024-01-01)", ["all"], "internal", "2024-01-01"),
    ("all/payment-plans.pdf", "Payment Plans", ["all"], "internal", "2025-07-01"),
    ("all/pause-and-extension-policy.pdf", "Pause and Extension Policy", ["all"], "internal", "2025-07-01"),
    ("all/response-time-commitments.pdf", "Response Time Commitments", ["all"], "internal", "2025-07-01"),
    ("all/customer-faq.md", "Customer FAQ", ["all"], "internal", "2025-09-15"),
    ("all/privacy-and-pii-handling.pdf", "Privacy and PII Handling Policy", ["all"], "internal", "2025-03-01"),
    ("support/refund-sop-2025.docx", "Refund Handling Procedure (2025-07-01)", ["support"], "internal", "2025-07-01"),
    ("support/refund-sop-2024.docx", "Refund Handling Procedure (2024-01-01)", ["support"], "internal", "2024-01-01"),
    ("support/complaint-escalation.docx", "Complaint Escalation Procedure", ["support"], "internal", "2025-05-01"),
    ("support/reply-templates-and-tone.docx", "Reply Templates and Tone Guide", ["support"], "internal", "2025-06-01"),
    ("support/new-agent-onboarding.docx", "New Support Agent Onboarding", ["support"], "internal", "2025-08-01"),
    ("support/case-notes-refund-day45.txt", "Case notes NB-20431 (refund on day 45)", ["support"], "confidential", None),
    ("support/case-notes-pause-request.txt", "Case notes NB-19877 (pause requests)", ["support"], "confidential", None),
    ("support/case-notes-escalated-complaint.txt", "Case notes NB-20118 (escalated complaint)", ["support"], "confidential", None),
    ("engineering/learner-platform-troubleshooting.md", "Learner Platform Troubleshooting", ["engineering", "support"], "internal", "2025-10-01"),
    ("finance/pricing-and-cost-breakdown.pdf", "Pricing and Cost Breakdown", ["finance"], "confidential", "2025-07-01"),
    ("hr/employee-handbook.docx", "Employee Handbook", ["hr"], "confidential", "2025-01-15"),
]


def table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def is_table_separator(line: str) -> bool:
    return line.startswith("|") and set(line.replace("|", "").strip()) <= {"-", " "}


def render_pdf(text: str, out: Path) -> None:
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()

    def write(line: str, size: int = 11, style: str = "", height: float = 6) -> None:
        pdf.set_font("Helvetica", style=style, size=size)
        pdf.multi_cell(0, height, line, new_x="LMARGIN", new_y="NEXT")

    for line in text.splitlines():
        if line.startswith("# "):
            write(line[2:], size=16, style="B", height=9)
        elif line.startswith("## "):
            pdf.ln(2)
            write(line[3:], size=13, style="B", height=8)
        elif is_table_separator(line):
            continue
        elif line.startswith("|"):
            write("   " + "  |  ".join(table_cells(line)), size=10)
        elif line.strip():
            write(line)
        else:
            pdf.ln(3)
    pdf.output(str(out))


def render_docx(text: str, out: Path) -> None:
    doc = Document()
    rows: list[list[str]] = []

    def flush_table() -> None:
        if not rows:
            return
        table = doc.add_table(rows=len(rows), cols=len(rows[0]))
        table.style = "Table Grid"
        for r, cells in enumerate(rows):
            for c, value in enumerate(cells):
                table.cell(r, c).text = value
        rows.clear()

    for line in text.splitlines():
        if line.startswith("|"):
            if not is_table_separator(line):
                rows.append(table_cells(line))
            continue
        flush_table()
        if line.startswith("# "):
            doc.add_heading(line[2:], level=1)
        elif line.startswith("## "):
            doc.add_heading(line[3:], level=2)
        elif line.startswith("- "):
            doc.add_paragraph(line[2:], style="List Bullet")
        elif line.strip():
            doc.add_paragraph(line)
    flush_table()
    doc.save(str(out))


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    manifest = {}
    for key, title, groups, sensitivity, version_date in DOCS:
        stem, ext = key.rsplit(".", 1)
        text = (SRC / f"{stem}.md").read_text(encoding="ascii")
        out = OUT / key
        out.parent.mkdir(parents=True, exist_ok=True)
        if ext == "pdf":
            render_pdf(text, out)
        elif ext == "docx":
            render_docx(text, out)
        else:  # txt and md are written as they are
            out.write_text(text, encoding="ascii")
        manifest[key] = {
            "title": title,
            "allowed_groups": groups,
            "sensitivity": sensitivity,
            "version_date": version_date,
            "source_url": None,
        }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {len(DOCS)} documents and manifest.json to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
