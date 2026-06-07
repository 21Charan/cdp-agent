"""
template/writer.py — Write generated answers back into a CDP Word template.

Operates on a deep copy of the original template.
Locates each field using coordinates from the Question Manifest.
Never modifies the original file.
"""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from lxml import etree


# ── Field type constants (must match parser.py) ───────────────────────────────
FT_CHECKBOX  = "checkbox"
FT_TABLE     = "table"
FT_FREE_TEXT = "free_text_sdt"
FT_NARRATIVE = "narrative"


class TemplateWriter:
    """
    Writes answers into a copy of the CDP Word template.

    Usage:
        writer = TemplateWriter(
            template_path=Path("data/templates/CDP_2025_Climate.docx"),
            output_path=Path("data/outputs/CDP_2025_Climate_FILLED.docx"),
        )
        writer.write_all(answers)  # answers = list of {question_id, answer, field_location, field_type}
        writer.save()
    """

    def __init__(self, template_path: Path, output_path: Path):
        self.template_path = template_path
        self.output_path = output_path
        # Load a fresh copy of the template into memory
        self.doc = Document(str(template_path))

    def save(self) -> None:
        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(self.output_path))
        print(f"  Filled template saved → {self.output_path}")

    def write_all(self, answers: list[dict]) -> dict[str, str]:
        """
        Write all answers into the document.

        Each answer dict should have:
            field_type      : str
            field_location  : dict (from manifest)
            answer          : str | bool   (bool for checkboxes)
            question_id     : str

        Returns dict mapping question_id → status ('written' | 'skipped' | 'error')
        """
        statuses = {}
        body_children = list(self.doc.element.body)

        for item in answers:
            qid = item.get("question_id", "")
            field_type = item.get("field_type", "")
            loc = item.get("field_location", {})
            answer = item.get("answer", "")

            try:
                if field_type == FT_CHECKBOX:
                    self._write_checkbox(loc, answer)
                elif field_type == FT_TABLE:
                    self._write_table_cell(body_children, loc, answer)
                elif field_type == FT_FREE_TEXT:
                    self._write_sdt(loc, answer)
                elif field_type == FT_NARRATIVE:
                    self._write_narrative(body_children, loc, answer)
                else:
                    statuses[qid] = "skipped"
                    continue
                statuses[qid] = "written"
            except Exception as e:
                print(f"    WARNING: Could not write field {qid} ({field_type}): {e}")
                statuses[qid] = "error"

        return statuses

    # ── Checkbox ──────────────────────────────────────────────────────────────

    def _write_checkbox(self, loc: dict, checked: bool) -> None:
        """Set a checkbox SDT to checked or unchecked by SDT title or ID."""
        sdt_title = loc.get("sdt_title", "")
        sdt_id = loc.get("sdt_id", "")

        for sdt in self.doc.element.body.findall(f".//{qn('w:sdt')}"):
            title = self._get_sdt_title(sdt)
            this_id = self._get_sdt_id(sdt)

            if (sdt_title and title == sdt_title) or (sdt_id and this_id == sdt_id):
                chk_el = sdt.find(f".//{qn('w:checkbox')}/{qn('w:checked')}")
                if chk_el is None:
                    chk_el = sdt.find(f".//{qn('w:checkbox')}/{qn('w:default')}")
                if chk_el is not None:
                    chk_el.set(qn("w:val"), "1" if checked else "0")
                    # Also update the displayed symbol in sdtContent
                    self._update_checkbox_display(sdt, checked)
                return

    def _update_checkbox_display(self, sdt, checked: bool) -> None:
        """Update the visible checkbox character in sdtContent."""
        content = sdt.find(f".//{qn('w:sdtContent')}")
        if content is None:
            return
        for t in content.findall(f".//{qn('w:t')}"):
            current = t.text or ""
            # Common checkbox chars: ☐ (unchecked), ☑ or ✓ (checked)
            if current in ("☐", "☑", "✓", "✗", "□", "■"):
                t.text = "☑" if checked else "☐"
                return

    # ── Table cell ────────────────────────────────────────────────────────────

    def _write_table_cell(self, body_children: list, loc: dict, text: str) -> None:
        """Find a table by index and write text into the specified cell."""
        table_idx = loc.get("table_index", 0)
        row_idx   = loc.get("row_index", 0)
        col_idx   = loc.get("col_index", 0)

        # table_index in the manifest is a body element index, not a table count
        # Find tables in body order
        tables_in_order = []
        for child in body_children:
            tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
            if tag == "tbl":
                tables_in_order.append(child)

        from docx.table import Table as DocxTable
        # Try by body element index first, then by table count
        target_tbl = None
        if table_idx < len(body_children):
            candidate = body_children[table_idx]
            tag = candidate.tag.split("}")[-1] if "}" in candidate.tag else candidate.tag
            if tag == "tbl":
                target_tbl = DocxTable(candidate, self.doc)

        if target_tbl is None and tables_in_order:
            # Fall back: pick nth table
            table_count_idx = min(table_idx // 1000, len(tables_in_order) - 1)
            target_tbl = DocxTable(tables_in_order[table_count_idx], self.doc)

        if target_tbl is None:
            raise ValueError(f"Could not locate table at index {table_idx}")

        cell = target_tbl.rows[row_idx].cells[col_idx]
        self._set_cell_text(cell, text)

    def _set_cell_text(self, cell, text: str) -> None:
        """Clear a cell's paragraphs and insert new text, preserving first paragraph style."""
        # Get formatting from first existing paragraph
        first_para = cell.paragraphs[0] if cell.paragraphs else None
        style_name = first_para.style.name if first_para and first_para.style else "Normal"

        # Clear all paragraphs
        tc = cell._tc
        for p in tc.findall(qn("w:p")):
            tc.remove(p)

        # Re-add one paragraph per line of text
        lines = text.split("\n")
        for line in lines:
            new_p = OxmlElement("w:p")
            new_r = OxmlElement("w:r")
            new_t = OxmlElement("w:t")
            new_t.text = line
            if line.startswith(" ") or line.endswith(" "):
                new_t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            new_r.append(new_t)
            new_p.append(new_r)
            tc.append(new_p)

    # ── Free-text SDT ─────────────────────────────────────────────────────────

    def _write_sdt(self, loc: dict, text: str) -> None:
        """Replace content of a rich-text or plain-text SDT."""
        sdt_title = loc.get("sdt_title", "")
        sdt_id    = loc.get("sdt_id", "")

        for sdt in self.doc.element.body.findall(f".//{qn('w:sdt')}"):
            title   = self._get_sdt_title(sdt)
            this_id = self._get_sdt_id(sdt)

            if (sdt_title and title == sdt_title) or (sdt_id and this_id == sdt_id):
                content = sdt.find(qn("w:sdtContent"))
                if content is None:
                    continue
                # Remove existing paragraphs
                for p in content.findall(qn("w:p")):
                    content.remove(p)
                # Insert new paragraphs
                for line in text.split("\n"):
                    new_p = OxmlElement("w:p")
                    new_r = OxmlElement("w:r")
                    new_t = OxmlElement("w:t")
                    new_t.text = line
                    if line.startswith(" ") or line.endswith(" "):
                        new_t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    new_r.append(new_t)
                    new_p.append(new_r)
                    content.append(new_p)
                return

        raise ValueError(f"SDT not found: title={sdt_title!r}, id={sdt_id!r}")

    # ── Narrative paragraph ───────────────────────────────────────────────────

    def _write_narrative(self, body_children: list, loc: dict, text: str) -> None:
        """Replace a marker paragraph with the generated narrative."""
        para_idx    = loc.get("paragraph_index", -1)
        marker_text = loc.get("marker_text", "")

        target_p = None

        # Try by index first
        if 0 <= para_idx < len(body_children):
            candidate = body_children[para_idx]
            tag = candidate.tag.split("}")[-1] if "}" in candidate.tag else candidate.tag
            if tag == "p":
                target_p = candidate

        # Fall back: search by marker text
        if target_p is None and marker_text:
            for child in body_children:
                tag = child.tag.split("}")[-1] if "}" in child.tag else child.tag
                if tag == "p":
                    content = "".join(child.itertext()).strip()
                    if content == marker_text or marker_text[:50] in content:
                        target_p = child
                        break

        if target_p is None:
            raise ValueError(f"Marker paragraph not found: {marker_text[:80]!r}")

        # Clear runs from the paragraph
        for r in target_p.findall(qn("w:r")):
            target_p.remove(r)
        for r in target_p.findall(f".//{qn('w:sdt')}"):
            target_p.remove(r)

        # Insert first line into the existing paragraph (preserves style)
        lines = text.split("\n")
        new_r = OxmlElement("w:r")
        new_t = OxmlElement("w:t")
        new_t.text = lines[0]
        new_t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        new_r.append(new_t)
        target_p.append(new_r)

        # Insert additional lines as new sibling paragraphs after target_p
        parent = target_p.getparent()
        insert_pos = list(parent).index(target_p) + 1
        for extra_line in lines[1:]:
            new_p = OxmlElement("w:p")
            new_r = OxmlElement("w:r")
            new_t = OxmlElement("w:t")
            new_t.text = extra_line
            new_t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            new_r.append(new_t)
            new_p.append(new_r)
            parent.insert(insert_pos, new_p)
            insert_pos += 1

    # ── XML helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _get_sdt_title(sdt) -> str:
        alias = sdt.find(f".//{qn('w:alias')}")
        if alias is not None:
            return alias.get(qn("w:val"), "")
        tag = sdt.find(f".//{qn('w:tag')}")
        if tag is not None:
            return tag.get(qn("w:val"), "")
        return ""

    @staticmethod
    def _get_sdt_id(sdt) -> str:
        id_el = sdt.find(f".//{qn('w:id')}")
        if id_el is not None:
            return id_el.get(qn("w:val"), "")
        return ""
