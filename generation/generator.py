"""
generation/generator.py — Two-stage CDP answer generator.

Stage 1: Factual grounding — answer strictly from retrieved source chunks.
Stage 2: Rubric alignment — restructure Stage 1 draft to target the
          desired CDP scoring band, using rubric language and evidence hierarchy.

The generator never adds unsupported claims. If source evidence is insufficient,
it returns an explicit gap notice rather than hallucinating.
"""

from __future__ import annotations

from typing import Optional

from openai import OpenAI

from config import cfg
from generation.retriever import format_context

# Field types
FT_CHECKBOX  = "checkbox"
FT_TABLE     = "table"
FT_FREE_TEXT = "free_text_sdt"
FT_NARRATIVE = "narrative"

_client: Optional[OpenAI] = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=cfg.openai_api_key)
    return _client


def _chat(messages: list[dict], temperature: float = 0.2) -> str:
    """Simple wrapper around the Chat Completions API."""
    response = _get_client().chat.completions.create(
        model=cfg.chat_model,
        messages=messages,
        temperature=temperature,
    )
    return response.choices[0].message.content or ""


# ── Stage 1: Factual draft ────────────────────────────────────────────────────

def _build_factual_system_prompt() -> str:
    """Build the Stage 1 system prompt, injecting the director's prompt if set."""
    from config import cfg
    base = """\
You are a sustainability disclosure expert preparing answers for a CDP questionnaire.
Your task is to write a factual, evidence-grounded answer using ONLY the source material provided.

Rules:
- Cite only facts that appear in the provided source excerpts.
- If the source material does not contain sufficient information to answer the question fully,
  respond with: "INSUFFICIENT_SOURCE_DATA: [describe what information is missing]"
- Do not extrapolate, infer, or add general knowledge not present in the sources.
- Match the answer format to the question type (prose, list, table row, etc.).
- Be concise but complete.
"""
    if cfg.director_prompt:
        base += f"\nAdditional guidance from the reporting team:\n{cfg.director_prompt}\n"
    return base


_FACTUAL_SYSTEM = _build_factual_system_prompt()

_FACTUAL_USER = """\
CDP Question: {question_text}

Answer format required: {answer_format_hint}
Approximate word limit: {word_limit} words

SOURCE MATERIAL:
{context}

Write the answer now. If evidence is insufficient, say INSUFFICIENT_SOURCE_DATA.
"""


def generate_factual_draft(
    question_text: str,
    field_type: str,
    answer_format_hint: str,
    word_limit: int,
    factual_chunks: list[dict],
) -> str:
    """Stage 1: Generate a strictly source-grounded draft answer."""
    context = format_context(factual_chunks)

    if not context.strip():
        return "INSUFFICIENT_SOURCE_DATA: No relevant source material found in the corpus for this question."

    # For checkboxes, use a classification prompt instead
    if field_type == FT_CHECKBOX:
        return _generate_checkbox_classification(question_text, context)

    user_msg = _FACTUAL_USER.format(
        question_text=question_text,
        answer_format_hint=answer_format_hint or "prose",
        word_limit=word_limit or 400,
        context=context,
    )

    return _chat([
        {"role": "system", "content": _FACTUAL_SYSTEM},
        {"role": "user",   "content": user_msg},
    ])


def _generate_checkbox_classification(question_text: str, context: str) -> str:
    """For checkbox questions, return 'APPLICABLE' or 'NOT_APPLICABLE' with reasoning."""
    prompt = f"""\
You are reviewing a CDP checkbox question. Based on the source material, determine whether
the option described is APPLICABLE or NOT APPLICABLE to this organisation.

Question / option: {question_text}

Source material:
{context}

Respond with exactly: APPLICABLE or NOT_APPLICABLE
Then on a new line, explain why in one sentence.
"""
    return _chat([{"role": "user", "content": prompt}])


# ── Stage 2: Rubric alignment ─────────────────────────────────────────────────

_RUBRIC_SYSTEM = """\
You are a CDP scoring specialist. Your job is to rewrite a draft CDP answer so that it:
1. Targets the specified CDP scoring band ({target_band}).
2. Follows the evidence hierarchy expected by CDP: governance → strategy → targets → performance → verification.
3. Uses language and framing from the CDP scoring rubric.
4. Does NOT add any claims not already present in the draft or source excerpts.
5. Preserves all factual content from the draft.
6. Clearly flags if the source evidence is insufficient to justify the target band.
"""

_RUBRIC_USER = """\
Target scoring band: {target_band}

ORIGINAL DRAFT ANSWER:
{draft}

RELEVANT SCORING RUBRIC EXCERPT:
{rubric_context}

Rewrite the answer to align with the {target_band} scoring band.
If the evidence cannot support {target_band}, state: "NOTE: Source evidence supports [lower band] only."
Then provide the best answer achievable from the available evidence.
"""


def align_to_rubric(
    draft: str,
    question_text: str,
    rubric_chunks: list[dict],
    target_band: Optional[str] = None,
) -> str:
    """Stage 2: Restructure the draft answer for maximum CDP scoring alignment."""
    target_band = target_band or cfg.target_scoring_band

    # Skip rubric alignment for insufficient data responses
    if draft.startswith("INSUFFICIENT_SOURCE_DATA"):
        return draft

    rubric_context = format_context(rubric_chunks, max_chars=4000)
    if not rubric_context.strip():
        # No rubric available — return draft as-is
        return draft

    system_msg = _RUBRIC_SYSTEM.format(target_band=target_band)
    user_msg = _RUBRIC_USER.format(
        target_band=target_band,
        draft=draft,
        rubric_context=rubric_context,
    )

    return _chat([
        {"role": "system", "content": system_msg},
        {"role": "user",   "content": user_msg},
    ])


# ── Combined pipeline ─────────────────────────────────────────────────────────

def generate_answer(
    question_text: str,
    field_type: str,
    answer_format_hint: str,
    word_limit: int,
    factual_chunks: list[dict],
    rubric_chunks: list[dict],
    target_band: Optional[str] = None,
) -> dict:
    """
    Run both generation stages for a single question.

    Returns:
        {
            "draft"         : str,   # Stage 1 output
            "final_answer"  : str,   # Stage 2 output (or same as draft if no rubric)
            "insufficient"  : bool,  # True if source data was insufficient
        }
    """
    draft = generate_factual_draft(
        question_text=question_text,
        field_type=field_type,
        answer_format_hint=answer_format_hint,
        word_limit=word_limit,
        factual_chunks=factual_chunks,
    )

    insufficient = draft.startswith("INSUFFICIENT_SOURCE_DATA")

    final = align_to_rubric(
        draft=draft,
        question_text=question_text,
        rubric_chunks=rubric_chunks,
        target_band=target_band,
    )

    return {
        "draft": draft,
        "final_answer": final,
        "insufficient": insufficient,
    }
