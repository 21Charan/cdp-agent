"""
review/sheet.py — Generate an Excel review workbook from completed CDP answers.

Produces one tab per CDP module (inferred from question ID prefix) plus
a Summary tab and a Sources tab. Confidence scores are colour-coded.
"""

from __future__ import annotations

from pathlib import Path
from datetime import datetime
from typing import Any

import openpyxl
from openpyxl.styles import (
    Font, PatternFill, Alignment, Border, Side, numbers
)
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

# Colour constants
CLR_HEADER_BG   = "1F3864"   # Dark blue header
CLR_HEADER_FG   = "FFFFFF"   # White text
CLR_MODULE_BG   = "2E74B5"   # Mid blue module rows
CLR_MODULE_FG   = "FFFFFF"
CLR_GREEN       = "C6EFCE"   # Confidence ≥ 75
CLR_GREEN_FG    = "276221"
CLR_AMBER       = "FFEB9C"   # Confidence 50–74
CLR_AMBER_FG    = "9C6500"
CLR_RED         = "FFC7CE"   # Confidence < 50
CLR_RED_FG      = "9C0006"
CLR_ALT_ROW     = "EBF3FB"   # Alternating row tint
CLR_FLAG        = "FFC7CE"   # Flagged for review


def _fill(hex_colour: str) -> PatternFill:
    return PatternFill("solid", fgColor=hex_colour)


def _font(bold=False, color="000000", size=10) -> Font:
    return Font(name="Arial", bold=bold, color=color, size=size)


def _thin_border() -> Border:
    s = Side(style="thin", color="BFBFBF")
    return Border(left=s, right=s, top=s, bottom=s)


def _center() -> Alignment:
    return Alignment(horizontal="center", vertical="center", wrap_text=True)


def _wrap() -> Alignment:
    return Alignment(vertical="top", wrap_text=True)


# ── Column schema ─────────────────────────────────────────────────────────────

COLUMNS = [
    ("Question ID",          12),
    ("Section",              16),
    ("Question Text",        45),
    ("Generated Answer",     65),
    ("Confidence Score",     14),
    ("Score Band",           12),
    ("CDP Band Targeted",    15),
    ("Retrieval Coverage",   15),
    ("LLM Judge Score",      13),
    ("Flag for Review",      13),
    ("Source Citations",     55),
    ("Review Status",        14),
    ("Reviewer Notes",       35),
]


def _module_from_question_id(qid: str) -> str:
    """Derive module name from CDP question ID prefix (e.g. C1.1 → Climate Change)."""
    prefix_map = {
        "C": "Climate Change",
        "W": "Water Security",
        "F": "Forests",
        "B": "Biodiversity",
        "P": "Plastics",
    }
    if qid and qid[0].upper() in prefix_map:
        return prefix_map[qid[0].upper()]
    return "Other"


def _format_citations(citations: list[dict]) -> str:
    """Format citation list to readable string."""
    lines = []
    for i, cit in enumerate(citations, 1):
        src = cit.get("source_file", "")
        page = cit.get("page", "")
        sim = cit.get("similarity", 0)
        excerpt = cit.get("excerpt", "")[:120]
        page_str = f", p.{page}" if page else ""
        lines.append(f"[{i}] {src}{page_str} (sim={sim:.2f})\n    {excerpt}")
    return "\n\n".join(lines)


def _write_header_row(ws, row: int = 1) -> None:
    for col_idx, (header, width) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=row, column=col_idx, value=header)
        cell.font = _font(bold=True, color=CLR_HEADER_FG, size=10)
        cell.fill = _fill(CLR_HEADER_BG)
        cell.alignment = _center()
        cell.border = _thin_border()
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _write_answer_row(ws, row: int, item: dict, shade: bool = False) -> None:
    qid    = item.get("question_id", "")
    score  = item.get("composite_score", 0)
    flag   = item.get("flag_for_review", False)
    band   = item.get("score_band", "")

    # Score background colour
    if score >= 75:
        score_bg, score_fg = CLR_GREEN, CLR_GREEN_FG
    elif score >= 50:
        score_bg, score_fg = CLR_AMBER, CLR_AMBER_FG
    else:
        score_bg, score_fg = CLR_RED, CLR_RED_FG

    row_bg = CLR_ALT_ROW if shade else "FFFFFF"

    citations = item.get("citations", [])
    citation_text = _format_citations(citations)

    values = [
        qid,
        _module_from_question_id(qid),
        item.get("question_text", ""),
        item.get("final_answer", ""),
        score,
        band.upper(),
        item.get("target_band", ""),
        item.get("retrieval_coverage", 0),
        item.get("llm_judge_total", 0),
        "YES" if flag else "",
        citation_text,
        "Pending",
        "",  # Reviewer notes — blank
    ]

    for col_idx, value in enumerate(values, 1):
        cell = ws.cell(row=row, column=col_idx, value=value)
        cell.alignment = _wrap()
        cell.border = _thin_border()
        cell.font = _font(size=9)

        # Special formatting
        if col_idx == 5:  # Confidence Score
            cell.fill = _fill(score_bg)
            cell.font = _font(bold=True, color=score_fg, size=9)
            cell.alignment = _center()
        elif col_idx == 6:  # Score Band
            cell.fill = _fill(score_bg)
            cell.font = _font(bold=True, color=score_fg, size=9)
            cell.alignment = _center()
        elif col_idx == 10 and flag:  # Flag for Review
            cell.fill = _fill(CLR_FLAG)
            cell.font = _font(bold=True, color="9C0006", size=9)
            cell.alignment = _center()
        else:
            cell.fill = _fill(row_bg)


def _add_review_status_validation(ws, start_row: int, end_row: int) -> None:
    """Add dropdown validation for Review Status column (col 12)."""
    dv = DataValidation(
        type="list",
        formula1='"Pending,Approved,Needs Revision,Escalate"',
        allow_blank=True,
        showErrorMessage=False,
    )
    ws.add_data_validation(dv)
    col_letter = get_column_letter(12)
    dv.add(f"{col_letter}{start_row}:{col_letter}{end_row}")


# ── Main builder ──────────────────────────────────────────────────────────────

def build_review_sheet(answers: list[dict], output_path: Path) -> None:
    """
    Build the complete Excel review workbook.

    answers: list of dicts, each containing all fields from the orchestrator state.
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)  # Remove default sheet

    # Group answers by module
    modules: dict[str, list[dict]] = {}
    for item in answers:
        module = _module_from_question_id(item.get("question_id", ""))
        modules.setdefault(module, []).append(item)

    # ── Module tabs ───────────────────────────────────────────────────────────
    for module_name, module_answers in modules.items():
        ws = wb.create_sheet(title=module_name[:31])  # Excel tab name limit
        ws.freeze_panes = "A2"

        _write_header_row(ws, row=1)

        for i, item in enumerate(module_answers):
            _write_answer_row(ws, row=i + 2, item=item, shade=(i % 2 == 1))

        _add_review_status_validation(ws, start_row=2, end_row=len(module_answers) + 1)

        ws.row_dimensions[1].height = 28
        for row_idx in range(2, len(module_answers) + 2):
            ws.row_dimensions[row_idx].height = 90

    # ── Summary tab ───────────────────────────────────────────────────────────
    ws_sum = wb.create_sheet(title="Summary", index=0)
    _write_summary_tab(ws_sum, answers)

    # ── Sources tab ───────────────────────────────────────────────────────────
    ws_src = wb.create_sheet(title="All Sources")
    _write_sources_tab(ws_src, answers)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    print(f"  Review sheet saved → {output_path}")


def _write_summary_tab(ws, answers: list[dict]) -> None:
    ws.title = "Summary"
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 15

    total    = len(answers)
    green    = sum(1 for a in answers if a.get("composite_score", 0) >= 75)
    amber    = sum(1 for a in answers if 50 <= a.get("composite_score", 0) < 75)
    red      = sum(1 for a in answers if a.get("composite_score", 0) < 50)
    flagged  = sum(1 for a in answers if a.get("flag_for_review", False))
    avg_score = round(sum(a.get("composite_score", 0) for a in answers) / total, 1) if total else 0

    rows = [
        ("CDP Response Automation — Review Summary", None),
        (f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}", None),
        ("", None),
        ("METRIC", "VALUE"),
        ("Total questions processed", total),
        ("Average confidence score", avg_score),
        ("High confidence (≥75) — Green", green),
        ("Medium confidence (50–74) — Amber", amber),
        ("Low confidence (<50) — Red", red),
        ("Flagged for mandatory review", flagged),
    ]

    for r_idx, (label, value) in enumerate(rows, 1):
        c1 = ws.cell(row=r_idx, column=1, value=label)
        if value is not None:
            c2 = ws.cell(row=r_idx, column=2, value=value)
            c2.font = _font(bold=True, size=11)
            c2.alignment = _center()

        if r_idx == 1:
            c1.font = _font(bold=True, color=CLR_HEADER_FG, size=13)
            c1.fill = _fill(CLR_HEADER_BG)
        elif r_idx == 4:
            c1.font = _font(bold=True, size=10)
            c1.fill = _fill("D9D9D9")
            ws.cell(row=r_idx, column=2).fill = _fill("D9D9D9")
        elif r_idx in (7,):
            c2.fill = _fill(CLR_GREEN)
        elif r_idx in (8,):
            c2.fill = _fill(CLR_AMBER)
        elif r_idx in (9, 10):
            c2.fill = _fill(CLR_RED)
        else:
            c1.font = _font(size=10)

    ws.row_dimensions[1].height = 24


def _write_sources_tab(ws, answers: list[dict]) -> None:
    ws.title = "All Sources"
    headers = ["Question ID", "Source File", "Page", "Similarity", "Doc Type", "Excerpt"]
    widths  = [12,            45,             6,     10,           14,          70]

    for col_idx, (h, w) in enumerate(zip(headers, widths), 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = _font(bold=True, color=CLR_HEADER_FG, size=10)
        cell.fill = _fill(CLR_HEADER_BG)
        cell.alignment = _center()
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    row = 2
    for item in answers:
        qid = item.get("question_id", "")
        for cit in item.get("citations", []):
            ws.cell(row=row, column=1, value=qid)
            ws.cell(row=row, column=2, value=cit.get("source_file", ""))
            ws.cell(row=row, column=3, value=cit.get("page", ""))
            ws.cell(row=row, column=4, value=cit.get("similarity", ""))
            ws.cell(row=row, column=5, value=cit.get("doc_type", ""))
            ws.cell(row=row, column=6, value=cit.get("excerpt", ""))
            for col in range(1, 7):
                ws.cell(row=row, column=col).alignment = _wrap()
                ws.cell(row=row, column=col).border = _thin_border()
                ws.cell(row=row, column=col).font = _font(size=9)
            row += 1
