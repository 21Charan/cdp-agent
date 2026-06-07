"""
orchestrator/graph.py - LangGraph state machine for the CDP answer pipeline.

Nodes:
    parse_template       -> emit question manifest
    process_all_questions -> retrieve + generate + score for each question
    write_to_template    -> fill the output .docx
    generate_review      -> produce Excel review sheet
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TypedDict

from langgraph.graph import StateGraph, END

from config import cfg
from generation.generator import generate_answer
from generation.retriever import retrieve_for_question, extract_citations
from generation.scorer import compute_confidence
from review.sheet import build_review_sheet
from template.parser import TemplateParser
from template.writer import TemplateWriter


# ── State definition ──────────────────────────────────────────────────────────

class CDPState(TypedDict):
    # Inputs
    template_path: str
    manifest_path: str
    target_band: str
    run_judge: bool

    # Intermediate
    manifest: list
    completed_answers: list

    # Outputs
    output_docx_path: str
    output_xlsx_path: str
    run_id: str
    errors: list


# ── Node: parse_template ──────────────────────────────────────────────────────

def node_parse_template(state: CDPState) -> dict:
    print("\n[1/4] Parsing CDP template...")
    template_path = Path(state["template_path"])
    manifest_path = state.get("manifest_path") or ""

    if manifest_path and Path(manifest_path).exists():
        manifest = TemplateParser.load_manifest(Path(manifest_path))
        print(f"  Loaded pre-existing manifest: {len(manifest)} questions")
    else:
        parser = TemplateParser(template_path)
        manifest = parser.parse()
        saved_path = template_path.with_suffix(".manifest.json")
        TemplateParser.save_manifest(manifest, saved_path)

    return {"manifest": manifest}


# ── Node: process one question ────────────────────────────────────────────────

def _process_question(state: CDPState, question: dict) -> dict:
    qid   = question.get("question_id", "")
    qtext = question.get("question_text", "")
    ftype = question.get("field_type", "narrative")
    fmt   = question.get("answer_format_hint", "prose")
    limit = int(question.get("estimated_word_limit") or 400)
    target_band = state.get("target_band") or cfg.target_scoring_band

    print(f"  Processing {qid}: {qtext[:60]}...")

    retrieval = retrieve_for_question(qtext, ftype)

    gen_result = generate_answer(
        question_text=qtext,
        field_type=ftype,
        answer_format_hint=fmt,
        word_limit=limit,
        factual_chunks=retrieval["factual_chunks"],
        rubric_chunks=retrieval["rubric_chunks"],
        target_band=target_band,
    )

    score_result = compute_confidence(
        question_text=qtext,
        answer=gen_result["final_answer"],
        all_chunks=retrieval["all_chunks"],
        target_band=target_band,
        run_judge=state.get("run_judge", True),
    )

    citations = extract_citations(retrieval["all_chunks"][:8])

    return {
        "question_id":    qid,
        "question_text":  qtext,
        "field_type":     ftype,
        "field_location": question.get("field_location", {}),
        "draft":          gen_result["draft"],
        "final_answer":   gen_result["final_answer"],
        "insufficient":   gen_result["insufficient"],
        "composite_score":           score_result["composite_score"],
        "retrieval_coverage":        score_result["retrieval_coverage"],
        "cross_source_consistency":  score_result["cross_source_consistency"],
        "llm_judge_total":           score_result["llm_judge_total"],
        "llm_judge_detail":          score_result["llm_judge_detail"],
        "flag_for_review":           score_result["flag_for_review"],
        "score_band":                score_result["score_band"],
        "target_band":               target_band,
        "citations":                 citations,
    }


# ── Node: process all questions ───────────────────────────────────────────────

def node_process_all_questions(state: CDPState) -> dict:
    print(f"\n[2/4] Processing {len(state['manifest'])} questions...")
    answers = []
    errors = list(state.get("errors") or [])

    for question in state["manifest"]:
        try:
            answers.append(_process_question(state, question))
        except Exception as e:
            qid = question.get("question_id", "?")
            print(f"    ERROR on {qid}: {e}")
            errors.append(f"{qid}: {e}")

    return {"completed_answers": answers, "errors": errors}


# ── Node: write_to_template ───────────────────────────────────────────────────

def node_write_to_template(state: CDPState) -> dict:
    print("\n[3/4] Writing answers to template...")
    template_path = Path(state["template_path"])
    output_path = cfg.output_dir / f"CDP_FILLED_{state['run_id']}.docx"

    writer = TemplateWriter(template_path, output_path)

    write_items = []
    for a in state["completed_answers"]:
        if a["field_type"] == "checkbox":
            answer = (
                "APPLICABLE" in a["final_answer"].upper()
                and "NOT_APPLICABLE" not in a["final_answer"].upper()
            )
        else:
            answer = a["final_answer"]

        write_items.append({
            "question_id":    a["question_id"],
            "field_type":     a["field_type"],
            "field_location": a["field_location"],
            "answer":         answer,
        })

    statuses = writer.write_all(write_items)
    writer.save()

    written = sum(1 for s in statuses.values() if s == "written")
    write_errors = [f"Write error on {k}" for k, v in statuses.items() if v == "error"]
    print(f"  Written: {written}/{len(write_items)} fields")

    return {
        "output_docx_path": str(output_path),
        "errors": list(state.get("errors") or []) + write_errors,
    }


# ── Node: generate_review ─────────────────────────────────────────────────────

def node_generate_review(state: CDPState) -> dict:
    print("\n[4/4] Generating review sheet...")
    output_path = cfg.output_dir / f"CDP_REVIEW_{state['run_id']}.xlsx"
    build_review_sheet(state["completed_answers"], output_path)
    return {"output_xlsx_path": str(output_path)}


# ── Graph assembly ────────────────────────────────────────────────────────────

def build_graph():
    g = StateGraph(CDPState)
    g.add_node("parse_template",        node_parse_template)
    g.add_node("process_all_questions", node_process_all_questions)
    g.add_node("write_to_template",     node_write_to_template)
    g.add_node("generate_review",       node_generate_review)
    g.set_entry_point("parse_template")
    g.add_edge("parse_template",        "process_all_questions")
    g.add_edge("process_all_questions", "write_to_template")
    g.add_edge("write_to_template",     "generate_review")
    g.add_edge("generate_review",       END)
    return g.compile()


# ── Run helper ────────────────────────────────────────────────────────────────

def run_pipeline(
    template_path,
    manifest_path=None,
    target_band=None,
    run_judge=True,
) -> dict:
    """
    Run the full CDP answer pipeline. Returns the final state dict.
    """
    cfg.validate()
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")

    initial_state = CDPState(
        template_path=str(template_path),
        manifest_path=str(manifest_path) if manifest_path else "",
        target_band=target_band or cfg.target_scoring_band,
        run_judge=run_judge,
        manifest=[],
        completed_answers=[],
        output_docx_path="",
        output_xlsx_path="",
        run_id=run_id,
        errors=[],
    )

    graph = build_graph()
    final_state = graph.invoke(initial_state)

    print(f"\nPipeline complete (run_id={run_id})")
    print(f"  Filled template: {final_state['output_docx_path']}")
    print(f"  Review sheet:    {final_state['output_xlsx_path']}")
    if final_state.get("errors"):
        print(f"  Errors ({len(final_state['errors'])}):")
        for err in final_state["errors"]:
            print(f"    - {err}")

    return final_state
