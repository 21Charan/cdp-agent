"""
embedder.py — Generate embeddings via OpenAI API.

Batches requests to stay within the API rate limit.
Caches nothing — FAISS handles persistence.
"""

from __future__ import annotations

import time
from typing import Optional

import numpy as np
from openai import OpenAI

from config import cfg

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=cfg.openai_api_key)
    return _client


BATCH_SIZE = 100        # Texts per API call (OpenAI limit: 2048 inputs, but 100 is safe)
RETRY_SLEEP = 5         # Seconds to wait on rate-limit error


def embed_texts(texts: list[str], model: Optional[str] = None) -> np.ndarray:
    """
    Embed a list of texts. Returns float32 ndarray of shape (len(texts), embedding_dim).

    Automatically batches and retries on rate limit errors.
    """
    model = model or cfg.embedding_model
    client = _get_client()
    all_embeddings = []

    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i : i + BATCH_SIZE]
        # Truncate to 8191 tokens (OpenAI hard limit) by capping character length
        batch = [t[:30_000] for t in batch]

        while True:
            try:
                response = client.embeddings.create(input=batch, model=model)
                batch_embeddings = [item.embedding for item in response.data]
                all_embeddings.extend(batch_embeddings)
                break
            except Exception as e:
                if "rate_limit" in str(e).lower() or "429" in str(e):
                    print(f"    Rate limit hit. Sleeping {RETRY_SLEEP}s...")
                    time.sleep(RETRY_SLEEP)
                else:
                    raise

    return np.array(all_embeddings, dtype=np.float32)


def embed_query(text: str) -> np.ndarray:
    """Embed a single query string. Returns 1D float32 array."""
    return embed_texts([text])[0]
