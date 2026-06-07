"""
template/parser.py — Parse a CDP Word questionnaire template into a Question Manifest.

The Question Manifest is a JSON list of question dicts. Each dict describes:
    - what the question asks
    - where the answer field is in the document (so the writer can fill it in)
    - what type of field it is (checkbox | table | free_text | narrative)

CDP Word templates use a mix of:
    1. SDT (Structured Document Tags) — content controls for checkboxes and text fields
    2. Tables with labelled cells
    3. Free paragraphs with placeholder markers ([Insert text here] etc.)

This parser handles all three. It walks the document XML directly for SDT detection,
and uses python-docx for higher-level paragraph/table iteration.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from docx import Document
from docx.oxml.ns import qn
from lxml import etree


# ── Field type constants ──────────────────────────────────────────────────────
FT_CHECKBOX  = "checkbox"
FT_TABLE     = "table"
FT_FREE_TEXT = "free_text_sdt"
FT_NARRATIVE = "narrative"

# Regex patterns for question detection
_Q_ID_PATTERN = re.compile(
    r"^([A-Z][0-9]+(?:\.[0-9]+[a-z]?)(?:\s+\([ivxlc]+\))?)\s*[:\-–—]?\s*(.+)?",
    re.IGNORECASE | re.DOTALL,
)
_PLACEHOLDER_PATTERN = re.compile(
    r"\[(?:insert|enter|provide|type|add|write|describe|please enter)[^\]]*\]",
    re.IGNORECASE,
)


# ── SDT helpers ───────────────────────────────────────────────────────────────

def _get_sdt_title(sdt_element) -> str:
    alias = sdt_element.find(f".//{qn('w:alias')}")
    if alias is not None:
        return alias.get(qn("w:val"), "")
    tag = sdt_element.find(f".//{qn('w:tag')}")
    if tag is not None:
        return tag.get(qn("w:val"), "")
    return ""


def _get_sdt_placeholder(sdt_element) -> str:
    """Return placeholder text from an SDT showingPlcHdr element."""
    content = sdt_element.find(f".//{qn('w:sdtContent')}")
    if content is not None:
        texts = content.itertext()
        return " ".join(texts).strip()
    return ""


def _is_checkbox_sdt(sdt_element) -> bool:
    return sdt_element.find(f".//{qn('w:checkbox')}") is not None


def _get_checkbox_state(sdt_element) -> bool:
    chk = sdt_element.find(f".//{qn('w:checkbox')}/{qn('w:checked')}")
    if chk is None:
        chk = sdt_element.find(f".//{qn('w:checkbox')}/{qn('w:default')}")
    if chk is not None:
        val = chk.get(qn("w:val"), "0")
        return val in ("1", "true", "on")
    return False


def _get_sdt_xml_id(sdt_element) -> Optional[str]:
    id_el = sdt_element.find(f".//{qn('w:id')}")
    if id_el is not None:
        return id_el.get(qn("w:val"))
    return None


# ── Main parser ───────────────────────────────────────────────────────────────

class TemplateParser:
    """
    Parses a CDP Word template and produces a Question Manifest.

    Usage:
        parser = TemplateParser(Path("data/templates/CDP_2025_Climate.docx"))
        manifest = parser.parse()
        parser.save_manifest(manifest, Path("data/templates/CDP_2025_Climate_manifest.json"))
    """

    def __init__(self, template_path: Path):
        self.path = template_path
        self.doc = Document(str(template_path))

    def parse(self) -> list[dict]:
        """
        Walk the document and extract all answerable fields.
        Returns list of question dicts (the manifest).
        """
        manifest = []

        # --- Pass 1: Extract SDT content controls (checkboxes + text fields) ---
        sdt_entries = self._extract_sdts()
        manifest.extend(sdt_entries)

        # --- Pass 2: Walk paragraphs and tables for narrative / table fields ---
        para_entries = self._extract_paragraphs_and_tables()
        manifest.extend(para_entries)

        # --- Assign sequential IDs if missing ---
        for i, entry in enumerate(manifest):
            if not entry.get("question_id"):
                entry["question_id"] = f"Q{i + 1:04d}"

        # --- Sort by document order (element_index) ---
        manifest.sort(key=lambda e: e.get("element_index", 9999))

        print(f"  Parsed {len(manifest)} question fields from {self.path.name}")
        return manifest

    # ── SDT pass ─────────────────────────────────────────────────────────────

    def _extract_sdts(self) -> list[dict]:
        body = self.doc.element.body
        results = []
        sdts = body.findall(f".//{qn('w:sdt')}")

        for sdt in sdts:
            title = _get_sdt_title(sdt)
            placeholder = _get_sdt_placeholder(sdt)
            sdt_id = _get_sdt_xml_id(sdt)

            if _is_checkbox_sdt(sdt):
                # Checkbox SDT — extract the label text from the surrounding paragraph
                parent = sdt.getparent()
                label = "".join(parent.itertext()).strip() if parent is not None else ""
                results.append({
                    "question_id": title or sdt_id or "",
                    "question_text": label or title,
                    "field_type": FT_CHECKBOX,
                    "field_location": {
                        "type": "sdt",
                        "sdt_id": sdt_id,
                        "sdt_title": title,
                    },
                    "default_checked": _get_checkbox_state(sdt),
                    "element_index": self._sdt_position(sdt),
                    "answer_format_hint": "boolean (checked/unchecked)",
                    "estimated_word_limit": None,
                })
            elif title and not _is_checkbox_sdt(sdt):
                # Rich-text / plain-text SDT — a free-text field
                results.append({
                    "question_id": title,
                    "question_text": placeholder or title,
                    "field_type": FT_FREE_TEXT,
                    "field_location": {
                        "type": "sdt",
                        "sdt_id": sdt_id,
                        "sdt_title": title,
                    },
                    "element_index": self._sdt_position(sdt),
                    "answer_format_hint": "text",
                    "estimated_word_limit": 500,
                })

        return results

    def _sdt_position(self, sdt) -> int:
        """Approximate document position of an SDT element."""
        body = self.doc.element.body
        for i, child in enumerate(body.iter()):
            if child is sdt:
                return i
        return 9999

    # ── Paragraph / table pass ────────────────────────────────────────────────

    def _extract_paragraphs_and_tables(self) -> list[dict]:
        results = []
        current_question_id = ""
        current_question_text = ""

        body_children = list(self.doc.element.body)

        for elem_idx, element in enumerate(body_children):
            tag = element.tag.split("}")[-1] if "}" in element.tag else element.tag

            if tag == "p":
                from docx.text.paragraph import Paragraph as DocxParagraph
                para = DocxParagraph(element, self.doc)
                text = para.text.strip()

                # Detect question ID patterns like "C1.1", "W2.3a", "F1.4 (i)"
                q_match = _Q_ID_PATTERN.match(text)
                if q_match:
                    current_question_id = q_match.group(1).strip()
                    current_question_text = text

                # Detect placeholder markers → narrative field
                elif _PLACEHOLDER_PATTERN.search(text):
                    results.append({
                        "question_id": current_question_id,
                        "question_text": current_question_text,
                        "field_type": FT_NARRATIVE,
                        "field_location": {
                            "type": "paragraph",
                            "paragraph_index": elem_idx,
                            "marker_text": text,
                        },
                        "element_index": elem_idx,
                        "answer_format_hint": "prose narrative",
                        "estimated_word_limit": 400,
                    })

            elif tag == "tbl":
                from docx.table import Table as DocxTable
                table = DocxTable(element, self.doc)
                table_fields = self._extract_table_fields(table, elem_idx, current_question_id, current_question_text)
                results.extend(table_fields)

        return results

    def _extract_table_fields(
        self,
        table,
        table_idx: int,
        question_id: str,
        question_text: str,
    ) -> list[dict]:
        """
        Detect answer cells within a table.
        Answer cells are identified as cells whose text contains a placeholder
        or is blank AND is adjacent to a labelled cell.
        """
        results = []

        for row_idx, row in enumerate(table.rows):
            for col_idx, cell in enumerate(row.cells):
                cell_text = " ".join(p.text.strip() for p in cell.paragraphs).strip()

                # Blank cell or placeholder → answer cell
                if not cell_text or _PLACEHOLDER_PATTERN.search(cell_text):
                    # Get label from adjacent cell (prefer left → above)
                    label = ""
                    if col_idx > 0:
                        label = " ".join(
                            p.text.strip() for p in row.cells[col_idx - 1].paragraphs
                        ).strip()
                    if not label and row_idx > 0:
                        try:
                            label = " ".join(
                                p.text.strip()
                                for p in table.rows[row_idx - 1].cells[col_idx].paragraphs
                            ).strip()
                        except IndexError:
                            pass

                    results.append({
                        "question_id": question_id,
                        "question_text": question_text or label,
                        "field_type": FT_TABLE,
                        "field_location": {
                            "type": "table",
                            "table_index": table_idx,
                            "row_index": row_idx,
                            "col_index": col_idx,
                            "cell_label": label,
                        },
                        "element_index": table_idx * 1000 + row_idx * 100 + col_idx,
                        "answer_format_hint": "text",
                        "estimated_word_limit": 200,
                    })

        return results

    # ── Save / Load manifest ──────────────────────────────────────────────────

    @staticmethod
    def save_manifest(manifest: list[dict], output_path: Path) -> None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        print(f"  Manifest saved → {output_path} ({len(manifest)} fields)")

    @staticmethod
    def load_manifest(manifest_path: Path) -> list[dict]:
        with open(manifest_path, encoding="utf-8") as f:
            return json.load(f)
