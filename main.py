"""
main.py - CLI entry point for the CDP Response Automation Agent.

Source document folders (drop files here before running):
  data/source_docs/guidance/        CDP reporting + scoring guidance docs
  data/source_docs/prior_answers/   Client previous CDP assessment answers
  data/source_docs/client_data/     Word/PDFs of client data + Excel file with web URLs
  data/source_docs/company_profile/ Target company context

Commands:
  ingest    Load all source documents into the vector store
  parse     Parse a CDP template and save the Question Manifest JSON
  run       Full pipeline: parse -> retrieve -> generate -> score -> write

Usage:
  python main.py ingest
  python main.py parse  --template "data/templates/CDP_2025_Climate.docx"
  python main.py run    --template "data/templates/CDP_2025_Climate.docx"
  python main.py run    --template "data/templates/CDP_2025_Climate.docx" --band leadership
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from config import cfg


@click.group()
def cli():
    """CDP Response Automation Agent."""
    pass


# ── ingest ────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--force", is_flag=True, default=False,
              help="Re-index all documents even if already indexed.")
def ingest(force: bool):
    """
    Load all source documents into the vector store.

    Reads from all 4 source folders automatically:
      guidance/        -> rubric index  (CDP scoring methodology)
      prior_answers/   -> rubric index  (previous assessment answers)
      client_data/     -> factual index (sustainability reports, data files)
                          Also reads web URLs from any .xlsx files found here.
      company_profile/ -> factual index (target company context)
    """
    from ingestion.pdf_loader import load_pdfs_from_dir
    from ingestion.docx_loader import load_docx_files_from_dir
    from ingestion.web_loader import load_urls
    from ingestion.excel_url_loader import load_excel_files_from_dir
    from ingestion.chunker import chunk_documents, chunk_summary
    from indexing.vector_store import VectorStore

    cfg.validate()

    namespace_docs = {"factual": [], "rubric": []}

    folder_config = [
        ("guidance",        cfg.source_guidance,        "rubric",  "CDP guidance + scoring rubric"),
        ("prior_answers",   cfg.source_prior_answers,   "rubric",  "Previous assessment answers"),
        ("client_data",     cfg.source_client_data,     "factual", "Client data files + web URLs"),
        ("company_profile", cfg.source_company_profile, "factual", "Company profile docs"),
    ]

    for folder_key, dirpath, namespace, label in folder_config:
        click.echo(f"\n[{folder_key}] {label} -> {namespace} index")
        docs = []

        pdf_docs = load_pdfs_from_dir(dirpath, doc_type=namespace)
        docs.extend(pdf_docs)

        word_docs = load_docx_files_from_dir(dirpath, doc_type=namespace)
        docs.extend(word_docs)

        if folder_key == "client_data":
            url_entries = load_excel_files_from_dir(dirpath)
            if url_entries:
                factual_urls = [e["url"] for e in url_entries if e["category"] != "rubric"]
                rubric_urls  = [e["url"] for e in url_entries if e["category"] == "rubric"]
                if factual_urls:
                    click.echo(f"  Fetching {len(factual_urls)} factual URL(s)...")
                    namespace_docs["factual"].extend(load_urls(factual_urls, doc_type="factual"))
                if rubric_urls:
                    click.echo(f"  Fetching {len(rubric_urls)} rubric URL(s)...")
                    namespace_docs["rubric"].extend(load_urls(rubric_urls, doc_type="rubric"))

        if not docs:
            click.echo(f"  (No documents found -- drop files into data/source_docs/{folder_key}/)")
        else:
            namespace_docs[namespace].extend(docs)

    for namespace in ["factual", "rubric"]:
        docs = namespace_docs[namespace]
        if not docs:
            click.echo(f"\n  [{namespace}] No documents to index.")
            continue

        click.echo(f"\nChunking {len(docs)} document sections for [{namespace}] index...")
        chunks = chunk_documents(docs)
        click.echo(chunk_summary(chunks))

        vs = VectorStore(namespace)
        if not force:
            try:
                vs.load()
                click.echo(f"  Existing [{namespace}] index has {vs._index.ntotal} vectors. Adding new chunks.")
            except FileNotFoundError:
                pass

        vs.add_chunks(chunks)
        vs.save()

    click.echo("\nDone. Ingestion complete.")


# ── parse ─────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--template", required=True, type=click.Path(exists=True),
              help="Path to CDP Word template (.docx)")
def parse(template: str):
    """
    Parse a CDP template and save the Question Manifest JSON.

    Run this first to check that all question fields were detected.
    Inspect the .manifest.json file before running the full pipeline.
    """
    from template.parser import TemplateParser
    from collections import Counter

    path = Path(template)
    parser = TemplateParser(path)
    manifest = parser.parse()

    manifest_path = path.with_suffix(".manifest.json")
    TemplateParser.save_manifest(manifest, manifest_path)

    click.echo(f"\nManifest saved: {manifest_path}")
    click.echo(f"Fields detected: {len(manifest)}")

    counts = Counter(q.get("field_type", "unknown") for q in manifest)
    for ft, count in sorted(counts.items()):
        click.echo(f"  {ft}: {count}")

    click.echo("\nReview the manifest JSON to verify fields are correct before running.")


# ── run ───────────────────────────────────────────────────────────────────────

@cli.command()
@click.option("--template", required=True, type=click.Path(exists=True),
              help="CDP Word template (.docx)")
@click.option("--manifest", "manifest_path", default=None, type=click.Path(),
              help="Pre-existing manifest JSON (optional -- auto-generated if not provided)")
@click.option("--band", default=None,
              help="Target CDP scoring band: awareness | management | leadership")
@click.option("--no-judge", is_flag=True, default=False,
              help="Skip LLM-as-judge scoring (faster, lower API cost, less accurate scores)")
def run(template: str, manifest_path, band, no_judge: bool):
    """
    Run the full CDP answer generation pipeline.

    Outputs appear in data/outputs/:
      CDP_FILLED_<timestamp>.docx  -- submission-ready filled template
      CDP_REVIEW_<timestamp>.xlsx  -- review sheet with scores and citations
    """
    from orchestrator.graph import run_pipeline

    if cfg.director_prompt:
        click.echo(f"\nDirector prompt loaded ({len(cfg.director_prompt)} chars)")
    else:
        click.echo(
            "\nNo director prompt configured. "
            "Add DIRECTOR_PROMPT=... to your .env file for best results."
        )

    final_state = run_pipeline(
        template_path=template,
        manifest_path=manifest_path,
        target_band=band,
        run_judge=not no_judge,
    )

    click.echo(f"\nOutputs ready in data/outputs/:")
    click.echo(f"  {Path(final_state['output_docx_path']).name}")
    click.echo(f"  {Path(final_state['output_xlsx_path']).name}")

    if final_state.get("errors"):
        click.echo(f"\n{len(final_state['errors'])} error(s) during run:")
        for err in final_state["errors"]:
            click.echo(f"  - {err}")


if __name__ == "__main__":
    cli()
