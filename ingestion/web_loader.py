"""
web_loader.py — Fetch text from web URLs.

Tries requests + BeautifulSoup first (fast, works for static pages).
Falls back to Playwright for JavaScript-rendered pages when BeautifulSoup
returns a near-empty body.
"""

from __future__ import annotations

import re
import time
from typing import Optional

import requests
from bs4 import BeautifulSoup

# Playwright is optional — only needed for JS-rendered pages
try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

_MIN_USEFUL_LENGTH = 200  # Characters — below this, assume JS-rendered
_REQUEST_TIMEOUT = 20     # Seconds


def _clean_html_text(text: str) -> str:
    text = re.sub(r"\s*\n\s*\n\s*", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _fetch_with_requests(url: str) -> Optional[str]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(url, headers=headers, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        # Remove navigation, header, footer, script, style
        for tag in soup(["nav", "header", "footer", "script", "style", "aside"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
        return _clean_html_text(text)
    except Exception as e:
        print(f"    requests failed for {url}: {e}")
        return None


def _fetch_with_playwright(url: str) -> Optional[str]:
    if not PLAYWRIGHT_AVAILABLE:
        print("    Playwright not installed. Run: pip install playwright && playwright install chromium")
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, wait_until="networkidle", timeout=30000)
            time.sleep(2)  # Let any deferred renders finish
            text = page.inner_text("body")
            browser.close()
            return _clean_html_text(text)
    except Exception as e:
        print(f"    Playwright failed for {url}: {e}")
        return None


def load_url(url: str, doc_type: str = "factual") -> Optional[dict]:
    """
    Fetch a URL and return a content dict, or None if retrieval failed.

    Returns dict with keys:
        text        : str — page text
        source_file : str — the URL
        doc_type    : str
        fetch_method: str — 'requests' | 'playwright'
    """
    print(f"  Fetching URL: {url}")

    text = _fetch_with_requests(url)

    if text and len(text) >= _MIN_USEFUL_LENGTH:
        method = "requests"
    else:
        print(f"    Static fetch returned thin content ({len(text or '')} chars). Trying Playwright...")
        text = _fetch_with_playwright(url)
        method = "playwright"

    if not text or len(text) < _MIN_USEFUL_LENGTH:
        print(f"    WARNING: Could not extract useful content from {url}")
        return None

    return {
        "text": text[:50_000],  # Cap at 50k chars to avoid runaway pages
        "source_file": url,
        "source_path": url,
        "doc_type": doc_type,
        "fetch_method": method,
        "page": 1,
    }


def load_urls(urls: list[str], doc_type: str = "factual") -> list[dict]:
    """Fetch a list of URLs. Skips failures."""
    results = []
    for url in urls:
        result = load_url(url, doc_type=doc_type)
        if result:
            results.append(result)
    return results
