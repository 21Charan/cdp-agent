"""
docx_loader.py — Extract text from Word (.docx) files.

Preserves heading hierarchy as metadata so downstream retrieval
can filter by section. Tables are flattened to row-delimited text.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Generator

from docx import Document
from docx.oxml.ns import qn


def _cell_text(cell) -> str:
    return " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())


def _table_to_text(table) -> str:
    """Convert a table to pipe-delimited rows."""
    rows = []
    for row in table.rows:
        cells = [_cell_text(c) for c in row.cells]
        rows.append(" | ".join(c for c in cells if c))
    return "\n".join(r for r in rows if r)


def _heading_level(paragraph) -> int | None:
    """Return heading level (1–6) or None if not a heading."""
    style = paragraph.style.name if paragraph.style else ""
    m = re.match(r"Heading (\d)", style)
    if m:
        return int(m.group(1))
    return None


def load_docx(path: Path, doc_type: str = "factual") -> Generator[dict, None, None]:
    """
    Yield one dict per logical section from a Word document.

    Each dict has keys:
        text            : str   — section text
        section_heading : str   — current heading text (or '' if none)
        heading_level   : int   — heading level of section_heading (1–6)
        source_file     : str   — filename
        doc_type        : str   — 'factual' | 'rubric' | 'prior_response'
        paragraph_index : int   — paragraph index of first paragraph in section
    """
    doc = Document(str(path))
    filename = path.name

    current_heading = ""
    current_level = 0
    buffer: list[str] = []
    buffer_start_idx = 0

    def flush(idx: int):
        text = "\n".join(buffer).strip()
        if text:
            yield {
                "text": text,
                "section_heading": current_heading,
                "heading_level": current_level,
                "source_file": filename,
                "source_path": str(path),
                "doc_type": doc_type,
                "paragraph_index": buffer_start_idx,
            }

    for i, element in enumerate(doc.element.body):
        tag = element.tag.split("}")[-1] if "}" in element.tag else element.tag

        if tag == "p":
            # It's a paragraph
            from docx.text.paragraph import Paragraph as DocxParagraph
            para = DocxParagraph(element, doc)
            level = _heading_level(para)
            text = para.text.strip()

            if level is not None and text:
                # Flush current buffer before starting new section
                yield from flush(i)
                buffer = []
                current_heading = text
                current_level = level
                buffer_start_idx = i
            elif text:
                buffer.append(text)

        elif tag == "tbl":
            # It's a table — extract and append to buffer
            from docx.table import Table as DocxTable
            table = DocxTable(element, doc)
            table_text = _table_to_text(table)
            if table_text:
                buffer.append(table_text)

    yield from flush(len(doc.element.body))


def load_docx_files_from_dir(directory: Path, doc_type: str = "factual") -> list[dict]:
    """Load all .docx files in a directory."""
    sections = []
    for docx_path in sorted(directory.glob("**/*.docx")):
        print(f"  Loading Word doc: {docx_path.name}")
        sections.extend(load_docx(docx_path, doc_type=doc_type))
    return sections
