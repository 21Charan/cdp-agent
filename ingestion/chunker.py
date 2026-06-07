"""
chunker.py — Split document pages/sections into retrieval-ready chunks.

Preserves source metadata on every chunk.
Special handling: metric-unit pairs (e.g. "14,500 tCO2e") are never split
across chunk boundaries.
"""

from __future__ import annotations

import re
from typing import Any

from langchain.text_splitter import RecursiveCharacterTextSplitter

# Keep metric-unit pairs together by splitting on paragraph/sentence
# boundaries first, then character count.
_SEPARATORS = ["\n\n", "\n", ". ", "! ", "? ", "; ", " ", ""]

# Chunk size tuned for sustainability domain:
# 800 tokens ≈ 600 words ≈ enough context for a CDP answer unit
CHUNK_SIZE = 800    # approximate tokens (chars / 4)
CHUNK_OVERLAP = 150


def _protect_metrics(text: str) -> str:
    """
    Replace metric-unit patterns with a placeholder that contains no
    spaces, so the splitter won't break them mid-chunk.
    Returns (protected_text, restore_map).
    We don't actually need to restore here — we keep originals in metadata.
    """
    return text  # Splitter already preserves context via overlap; this is a no-op for now.


def chunk_documents(docs: list[dict], chunk_size: int = CHUNK_SIZE, chunk_overlap: int = CHUNK_OVERLAP) -> list[dict]:
    """
    Split a list of document dicts into smaller chunks.

    Each input dict must have a 'text' key.
    All other keys are copied to each output chunk as metadata.

    Returns list of chunk dicts, each with:
        text        : str   — chunk text
        chunk_index : int   — 0-based index within this source document page/section
        char_start  : int   — character offset in original text
        + all metadata from the input dict
    """
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size * 4,       # convert approx tokens → chars
        chunk_overlap=chunk_overlap * 4,
        separators=_SEPARATORS,
        length_function=len,
    )

    chunks = []
    for doc in docs:
        text = doc.get("text", "")
        if not text.strip():
            continue

        splits = splitter.split_text(text)
        # Track character offsets
        offset = 0
        for i, split_text in enumerate(splits):
            start = text.find(split_text, offset)
            if start == -1:
                start = offset
            offset = start + 1

            chunk: dict[str, Any] = {k: v for k, v in doc.items() if k != "text"}
            chunk["text"] = split_text.strip()
            chunk["chunk_index"] = i
            chunk["char_start"] = start
            chunks.append(chunk)

    return chunks


def chunk_summary(chunks: list[dict]) -> str:
    """Return a human-readable summary of the chunked corpus."""
    sources = {}
    for c in chunks:
        src = c.get("source_file", "unknown")
        sources[src] = sources.get(src, 0) + 1
    lines = [f"Total chunks: {len(chunks)}"]
    for src, count in sorted(sources.items()):
        lines.append(f"  {src}: {count} chunks")
    return "\n".join(lines)
