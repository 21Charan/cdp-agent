"""
pdf_loader.py — Extract text and tables from PDF files.

Uses PyMuPDF (fitz) as the primary extractor.
Falls back to pdfplumber for pages that contain complex tables.
Each page is returned as a dict with text content and metadata.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Generator

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None  # type: ignore

try:
    import pdfplumber
except ImportError:
    pdfplumber = None  # type: ignore


def _clean(text: str) -> str:
    """Strip excessive whitespace and control characters."""
    text = re.sub(r"\s*\n\s*\n\s*", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def load_pdf(path: Path, doc_type: str = "factual") -> Generator[dict, None, None]:
    """
    Yield one dict per page from a PDF.

    Each dict has keys:
        text        : str   — page text
        page        : int   — 1-based page number
        source_file : str   — filename
        doc_type    : str   — 'factual' | 'rubric' | 'prior_response'
        ocr_sourced : bool  — True if text came from OCR (not yet implemented)
        has_tables  : bool  — True if pdfplumber detected tables on this page
    """
    if fitz is None:
        raise ImportError("pymupdf is required: pip install pymupdf")

    doc = fitz.open(str(path))
    filename = path.name

    for page_num, page in enumerate(doc, start=1):
        # Primary extraction via PyMuPDF
        text = page.get_text("text")  # type: ignore[attr-defined]
        has_tables = False

        # Supplement with pdfplumber for table-heavy pages
        if pdfplumber is not None:
            try:
                with pdfplumber.open(str(path)) as plumb_doc:
                    plumb_page = plumb_doc.pages[page_num - 1]
                    tables = plumb_page.extract_tables()
                    if tables:
                        has_tables = True
                        # Append table content as structured text if not already in fitz output
                        for table in tables:
                            for row in table:
                                row_text = " | ".join(
                                    (cell or "").strip() for cell in row if cell
                                )
                                if row_text and row_text not in text:
                                    text += "\n" + row_text
            except Exception:
                pass  # pdfplumber failure is non-fatal

        cleaned = _clean(text)
        if not cleaned:
            continue  # Skip blank pages

        yield {
            "text": cleaned,
            "page": page_num,
            "source_file": filename,
            "source_path": str(path),
            "doc_type": doc_type,
            "ocr_sourced": False,
            "has_tables": has_tables,
        }

    doc.close()


def load_pdfs_from_dir(directory: Path, doc_type: str = "factual") -> list[dict]:
    """Load all PDFs in a directory. Returns flat list of page dicts."""
    pages = []
    for pdf_path in sorted(directory.glob("**/*.pdf")):
        print(f"  Loading PDF: {pdf_path.name}")
        pages.extend(load_pdf(pdf_path, doc_type=doc_type))
    return pages
