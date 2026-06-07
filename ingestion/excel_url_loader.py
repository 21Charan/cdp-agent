"""
ingestion/excel_url_loader.py — Read web URLs from an Excel file.

Expected Excel format (any sheet):
  A column named "URL" (or "url", "Link", "Web Link", "Website")
  containing one URL per row.

  Optional columns:
    "Label" / "Name" / "Description"  → used as the doc label in citations
    "Category" / "Type"               → used to route to factual vs rubric index

The loader returns a list of URL strings ready for web_loader.load_urls().
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import openpyxl

# Column names the loader will look for (case-insensitive)
_URL_COLUMN_NAMES = {"url", "link", "web link", "website", "web_link", "webpage", "source url"}
_LABEL_COLUMN_NAMES = {"label", "name", "description", "title", "source name"}
_CATEGORY_COLUMN_NAMES = {"category", "type", "doc type", "namespace"}


def _find_column(headers: list[str], target_names: set[str]) -> Optional[int]:
    """Return 0-based column index of the first matching header, or None."""
    for i, h in enumerate(headers):
        if (h or "").strip().lower() in target_names:
            return i
    return None


def load_urls_from_excel(excel_path: Path) -> list[dict]:
    """
    Read URLs from all sheets in an Excel file.

    Returns list of dicts:
        url      : str
        label    : str  (from Label column, or the URL itself)
        category : str  (from Category column, or 'factual')
    """
    wb = openpyxl.load_workbook(str(excel_path), read_only=True, data_only=True)
    results = []

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            continue

        # First row is headers
        headers = [str(h or "").strip() for h in rows[0]]
        url_col   = _find_column(headers, _URL_COLUMN_NAMES)
        label_col = _find_column(headers, _LABEL_COLUMN_NAMES)
        cat_col   = _find_column(headers, _CATEGORY_COLUMN_NAMES)

        if url_col is None:
            print(f"  Sheet '{sheet_name}': no URL column found (headers: {headers}). Skipping.")
            continue

        print(f"  Sheet '{sheet_name}': reading URLs from column '{headers[url_col]}'")

        for row in rows[1:]:
            url = str(row[url_col] or "").strip()
            if not url or not url.startswith("http"):
                continue

            label = str(row[label_col] or url).strip() if label_col is not None else url
            category = str(row[cat_col] or "factual").strip().lower() if cat_col is not None else "factual"

            results.append({
                "url": url,
                "label": label,
                "category": category,  # 'factual' or 'rubric'
            })

    wb.close()
    print(f"  Found {len(results)} URLs in {excel_path.name}")
    return results


def load_excel_files_from_dir(directory: Path) -> list[dict]:
    """
    Find all .xlsx files in a directory and extract URLs from them.
    Returns flat list of URL dicts.
    """
    urls = []
    for xlsx_path in sorted(directory.glob("**/*.xlsx")):
        print(f"  Reading URL spreadsheet: {xlsx_path.name}")
        urls.extend(load_urls_from_excel(xlsx_path))
    return urls
