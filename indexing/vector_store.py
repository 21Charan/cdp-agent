"""
vector_store.py — FAISS-backed vector store with namespaced indices.

Two namespaces:
    'factual'  — sustainability reports, BEP disclosures, regulatory filings
    'rubric'   — CDP scoring guidance, essential criteria docs, prior-year responses

Each namespace is a separate FAISS index stored on disk.
Metadata (source, page, doc_type, etc.) is stored in a parallel JSON file.
"""

from __future__ import annotations

import json
import pickle
from pathlib import Path
from typing import Optional

import faiss
import numpy as np

from config import cfg
from indexing.embedder import embed_texts, embed_query

VALID_NAMESPACES = {"factual", "rubric"}


class VectorStore:
    """
    Wraps a FAISS flat-L2 index with metadata storage.

    Usage:
        vs = VectorStore("factual")
        vs.add_chunks(chunks)          # chunks = list[dict] with 'text' key
        vs.save()

        # Later:
        vs = VectorStore("factual")
        vs.load()
        results = vs.search("What are Scope 1 emissions?", top_k=10)
    """

    def __init__(self, namespace: str):
        if namespace not in VALID_NAMESPACES:
            raise ValueError(f"namespace must be one of {VALID_NAMESPACES}, got {namespace!r}")
        self.namespace = namespace
        self._index_path = cfg.index_dir / f"{namespace}.faiss"
        self._meta_path = cfg.index_dir / f"{namespace}.json"
        self._index: Optional[faiss.IndexFlatL2] = None
        self._metadata: list[dict] = []
        self._dim: Optional[int] = None

    # ── Build ─────────────────────────────────────────────────────────────────

    def add_chunks(self, chunks: list[dict]) -> None:
        """Embed chunks and add to the index. Call save() after."""
        if not chunks:
            return

        texts = [c["text"] for c in chunks]
        print(f"  Embedding {len(texts)} chunks for namespace '{self.namespace}'...")
        embeddings = embed_texts(texts)

        if self._index is None:
            self._dim = embeddings.shape[1]
            self._index = faiss.IndexFlatL2(self._dim)

        # Normalise embeddings for cosine-similarity interpretation
        faiss.normalize_L2(embeddings)
        self._index.add(embeddings)

        # Strip 'text' from metadata to save space (we keep it separately below)
        for chunk, vec in zip(chunks, embeddings):
            meta = {k: v for k, v in chunk.items()}
            self._metadata.append(meta)

        print(f"  Index '{self.namespace}' now has {self._index.ntotal} vectors.")

    # ── Persist ───────────────────────────────────────────────────────────────

    def save(self) -> None:
        """Persist index and metadata to disk."""
        cfg.index_dir.mkdir(parents=True, exist_ok=True)
        if self._index is not None:
            faiss.write_index(self._index, str(self._index_path))
        with open(self._meta_path, "w", encoding="utf-8") as f:
            json.dump(self._metadata, f, ensure_ascii=False, indent=2)
        print(f"  Saved index '{self.namespace}' → {self._index_path}")

    def load(self) -> None:
        """Load index and metadata from disk."""
        if not self._index_path.exists():
            raise FileNotFoundError(
                f"No index found at {self._index_path}. "
                "Run the ingest command first."
            )
        self._index = faiss.read_index(str(self._index_path))
        with open(self._meta_path, encoding="utf-8") as f:
            self._metadata = json.load(f)
        self._dim = self._index.d
        print(f"  Loaded index '{self.namespace}': {self._index.ntotal} vectors.")

    def is_loaded(self) -> bool:
        return self._index is not None

    # ── Search ────────────────────────────────────────────────────────────────

    def search(self, query: str, top_k: Optional[int] = None) -> list[dict]:
        """
        Semantic search. Returns list of chunk dicts sorted by relevance,
        each with an added 'similarity' key (0–1, higher is better).
        """
        if self._index is None:
            self.load()

        top_k = top_k or cfg.retrieval_top_k
        if self._index.ntotal == 0:
            return []

        top_k = min(top_k, self._index.ntotal)
        q_vec = embed_query(query).reshape(1, -1).astype(np.float32)
        faiss.normalize_L2(q_vec)

        distances, indices = self._index.search(q_vec, top_k)

        results = []
        for dist, idx in zip(distances[0], indices[0]):
            if idx < 0:
                continue
            meta = dict(self._metadata[idx])
            # Convert L2 distance to cosine similarity: sim = 1 - dist/2 (for normalised vecs)
            meta["similarity"] = float(max(0.0, 1.0 - dist / 2.0))
            results.append(meta)

        return results


# ── Convenience loaders ───────────────────────────────────────────────────────

_stores: dict[str, VectorStore] = {}


def get_store(namespace: str) -> VectorStore:
    """Return a cached, loaded VectorStore for the given namespace."""
    if namespace not in _stores:
        vs = VectorStore(namespace)
        try:
            vs.load()
        except FileNotFoundError:
            pass  # Empty store — will be populated by ingest
        _stores[namespace] = vs
    return _stores[namespace]
