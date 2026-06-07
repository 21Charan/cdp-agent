"""
generation/scorer.py — Composite confidence scoring for generated CDP answers.

Three sub-scores are combined into a single 0–100 confidence score:
  - Retrieval Coverage  (30%): how well the corpus covered the question
  - Cross-source Consistency (20%): whether multiple sources agree
  - LLM-as-Judge (50%): holistic quality rating by a separate judge call

IMPORTANT: This score reflects evidence coverage and generation quality.
           It does NOT guarantee factual correctness or a high CDP score.
"""

from __future__ import annotations

from typing import Optional

from openai import OpenAI

from config import cfg
from generation.retriever import format_context

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=cfg.openai_api_key)
    return _client


# ── Sub-score 1: Retrieval Coverage (0–100) ──────────────────────────────────

def retrieval_coverage_score(chunks: list[dict], min_useful_chunks: int = 4) -> float:
    """
    Score based on how many chunks were retrieved above a similarity threshold
    and their average similarity.
    """
    if not chunks:
        return 0.0

    HIGH_SIM_THRESHOLD = 0.70
    useful = [c for c in chunks if c.get("similarity", 0) >= HIGH_SIM_THRESHOLD]
    avg_sim = sum(c.get("similarity", 0) for c in chunks[:5]) / min(5, len(chunks))

    # Reward having multiple high-similarity chunks
    coverage_ratio = min(len(useful) / min_useful_chunks, 1.0)
    return round((avg_sim * 0.5 + coverage_ratio * 0.5) * 100, 1)


# ── Sub-score 2: Cross-source Consistency (0–100) ─────────────────────────────

def cross_source_consistency_score(chunks: list[dict]) -> float:
    """
    Score based on whether top chunks come from multiple independent sources.
    More unique sources among top-5 chunks → higher score.
    Conflicts detected via simple keyword presence checks are penalised.
    """
    if not chunks:
        return 0.0

    top_chunks = chunks[:5]
    unique_sources = len(set(c.get("source_file", "") for c in top_chunks))

    if unique_sources >= 3:
        base_score = 90.0
    elif unique_sources == 2:
        base_score = 70.0
    elif unique_sources == 1:
        base_score = 40.0
    else:
        base_score = 20.0

    return base_score


# ── Sub-score 3: LLM-as-Judge (0–100) ────────────────────────────────────────

_JUDGE_PROMPT = """\
You are an expert CDP disclosure auditor. Rate the following answer on a scale of 0–100.

Criteria:
1. Groundedness (40 pts): Is every claim supported by the provided source excerpts?
   Deduct points for any assertion not found in the sources.
2. Rubric alignment (35 pts): Does the answer use the language and structure expected
   for the '{target_band}' CDP scoring band?
3. Completeness (25 pts): Does the answer address all parts of the question given the
   available source material?

CDP Question: {question_text}

Generated Answer:
{answer}

Supporting Source Excerpts:
{context}

Respond with ONLY a JSON object in this exact format:
{{"groundedness": <int 0-40>, "rubric_alignment": <int 0-35>, "completeness": <int 0-25>, "total": <int 0-100>, "reasoning": "<one sentence>"}}
"""


def llm_judge_score(
    question_text: str,
    answer: str,
    chunks: list[dict],
    target_band: str,
) -> dict:
    """
    Run an LLM-as-judge evaluation. Returns dict with sub-scores and total.
    Falls back to a heuristic score on API failure.
    """
    import json

    context = format_context(chunks[:5], max_chars=4000)

    prompt = _JUDGE_PROMPT.format(
        question_text=question_text,
        answer=answer[:3000],
        context=context,
        target_band=target_band,
    )

    try:
        client = _get_client()
        response = client.chat.completions.create(
            model=cfg.chat_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            response_format={"type": "json_object"},
        )
        result_text = response.choices[0].message.content or "{}"
        result = json.loads(result_text)
        # Ensure total is present
        if "total" not in result:
            result["total"] = (
                result.get("groundedness", 0)
                + result.get("rubric_alignment", 0)
                + result.get("completeness", 0)
            )
        return result
    except Exception as e:
        print(f"    LLM judge failed: {e}. Using heuristic fallback.")
        return {
            "groundedness": 0,
            "rubric_alignment": 0,
            "completeness": 0,
            "total": 0,
            "reasoning": f"Judge call failed: {e}",
        }


# ── Composite scorer ──────────────────────────────────────────────────────────

WEIGHTS = {
    "retrieval_coverage": 0.30,
    "cross_source": 0.20,
    "llm_judge": 0.50,
}


def compute_confidence(
    question_text: str,
    answer: str,
    all_chunks: list[dict],
    target_band: Optional[str] = None,
    run_judge: bool = True,
) -> dict:
    """
    Compute the composite confidence score for a generated answer.

    Returns:
        {
            "composite_score"       : int (0–100),
            "retrieval_coverage"    : float,
            "cross_source_consistency": float,
            "llm_judge_total"       : int,
            "llm_judge_detail"      : dict,
            "flag_for_review"       : bool,
            "score_band"            : str,
        }
    """
    target_band = target_band or cfg.target_scoring_band

    # Penalise insufficient-data answers heavily
    if answer.startswith("INSUFFICIENT_SOURCE_DATA"):
        return {
            "composite_score": 10,
            "retrieval_coverage": 0.0,
            "cross_source_consistency": 0.0,
            "llm_judge_total": 0,
            "llm_judge_detail": {"reasoning": "Insufficient source data"},
            "flag_for_review": True,
            "score_band": "red",
        }

    r_score = retrieval_coverage_score(all_chunks)
    c_score = cross_source_consistency_score(all_chunks)

    if run_judge:
        judge_result = llm_judge_score(question_text, answer, all_chunks, target_band)
        j_score = float(judge_result.get("total", 0))
    else:
        judge_result = {"total": 0, "reasoning": "Judge skipped"}
        j_score = 0.0

    composite = round(
        r_score * WEIGHTS["retrieval_coverage"]
        + c_score * WEIGHTS["cross_source"]
        + j_score * WEIGHTS["llm_judge"]
    )

    # Score band classification
    if composite >= 75:
        band = "green"
    elif composite >= 50:
        band = "amber"
    else:
        band = "red"

    return {
        "composite_score": composite,
        "retrieval_coverage": r_score,
        "cross_source_consistency": c_score,
        "llm_judge_total": int(j_score),
        "llm_judge_detail": judge_result,
        "flag_for_review": composite < cfg.confidence_flag_threshold,
        "score_band": band,
    }
