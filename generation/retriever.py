"""
generation/retriever.py — Retrieve relevant chunks from the vector store.

Supports separate queries against the 'factual' and 'rubric' namespaces,
then merges results with a priority weighting for CDP answer generation.
"""

from __future__ import annotations

from config import cfg
from indexing.vector_store import get_store

# Field types (must match template/parser.py)
FT_CHECKBOX  = "checkbox"
FT_TABLE     = "table"
FT_FREE_TEXT = "free_text_sdt"
FT_NARRATIVE = "narrative"


def retrieve_for_question(
    question_text: str,
    field_type: str,
    top_k: int | None = None,
) -> dict:
    """
    Retrieve context chunks for a single CDP question.

    Returns:
        {
            "factual_chunks" : list[dict],   # from factual index
            "rubric_chunks"  : list[dict],   # from rubric index
            "all_chunks"     : list[dict],   # merged, sorted by similarity
        }
    """
    top_k = top_k or cfg.retrieval_top_k

    factual_store = get_store("factual")
    rubric_store  = get_store("rubric")

    # Always query factual
    factual_chunks = factual_store.search(question_text, top_k=top_k)

    # For checkbox questions, also search rubric for "applicability" guidance
    # For narrative/table, always include rubric chunks
    rubric_k = 3 if field_type == FT_CHECKBOX else 5
    rubric_chunks = rubric_store.search(question_text, top_k=rubric_k)

    # Merge, removing duplicates (same source_file + chunk_index)
    seen = set()
    merged = []
    for chunk in factual_chunks + rubric_chunks:
        key = (chunk.get("source_file", ""), chunk.get("chunk_index", 0))
        if key not in seen:
            seen.add(key)
            merged.append(chunk)

    merged.sort(key=lambda c: c.get("similarity", 0), reverse=True)

    return {
        "factual_chunks": factual_chunks,
        "rubric_chunks": rubric_chunks,
        "all_chunks": merged,
    }


def format_context(chunks: list[dict], max_chars: int = 12_000) -> str:
    """
    Format retrieved chunks into a context string for the LLM prompt.
    Includes source attribution for each chunk.
    """
    parts = []
    total = 0
    for i, chunk in enumerate(chunks, 1):
        source = chunk.get("source_file", "unknown")
        page   = chunk.get("page", "")
        text   = chunk.get("text", "")
        page_str = f", p.{page}" if page else ""
        header = f"[Source {i}: {source}{page_str}]"
        block = f"{header}\n{text}"
        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block)
    return "\n\n---\n\n".join(parts)


def extract_citations(chunks: list[dict]) -> list[dict]:
    """
    Extract a clean citation list from retrieved chunks.
    Each citation has: source_file, page, chunk_index, similarity, excerpt.
    """
    citations = []
    for chunk in chunks:
        text = chunk.get("text", "")
        excerpt = text[:200].replace("\n", " ").strip()
        if len(text) > 200:
            excerpt += "..."
        citations.append({
            "source_file": chunk.get("source_file", ""),
            "source_path": chunk.get("source_path", ""),
            "page": chunk.get("page", ""),
            "chunk_index": chunk.get("chunk_index", ""),
            "doc_type": chunk.get("doc_type", ""),
            "similarity": round(chunk.get("similarity", 0.0), 3),
            "excerpt": excerpt,
        })
    return citations
