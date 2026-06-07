"""
config.py — Central configuration for the CDP Agent.
Reads from .env (or environment). Import `cfg` everywhere.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent


def _path(env_key: str, default: str) -> Path:
    return ROOT / os.getenv(env_key, default)


class Config:
    # ── OpenAI ──────────────────────────────────────────────────────────────
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    chat_model: str     = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o")
    embedding_model: str = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-large")

    # ── Retrieval ────────────────────────────────────────────────────────────
    retrieval_top_k: int = int(os.getenv("RETRIEVAL_TOP_K", "10"))
    target_scoring_band: str = os.getenv("TARGET_SCORING_BAND", "leadership")

    # ── Confidence scoring ───────────────────────────────────────────────────
    confidence_flag_threshold: int = int(os.getenv("CONFIDENCE_FLAG_THRESHOLD", "50"))

    # ── Source document folders ──────────────────────────────────────────────
    # Folder 1: CDP reporting guidance + scoring rubric (combined documents)
    #   Drop: CDP_Guidance.pdf, CDP_Scoring_Methodology.pdf, etc.
    source_guidance: Path = _path("SOURCE_GUIDANCE_DIR", "data/source_docs/guidance")

    # Folder 2: Client's previous year CDP responses / assessment answers
    #   Drop: PriorYear_CDP_Response.docx, Last_Assessment_Answers.pdf, etc.
    source_prior_answers: Path = _path("SOURCE_PRIOR_ANSWERS_DIR", "data/source_docs/prior_answers")

    # Folder 3: Required client data — Word/PDFs + Excel file with web URLs
    #   Drop: Sustainability_Report.pdf, GHG_Inventory.docx, WebLinks.xlsx, etc.
    source_client_data: Path = _path("SOURCE_CLIENT_DATA_DIR", "data/source_docs/client_data")

    # Folder 4: Company-specific context for the target company
    #   Drop: Company_Overview.docx, BEP_Disclosures.pdf, Annual_Report.pdf, etc.
    source_company_profile: Path = _path("SOURCE_COMPANY_PROFILE_DIR", "data/source_docs/company_profile")

    # ── Other paths ──────────────────────────────────────────────────────────
    index_dir: Path    = _path("INDEX_DIR",    "data/indices")
    templates_dir: Path = _path("TEMPLATES_DIR", "data/templates")
    output_dir: Path   = _path("OUTPUT_DIR",   "data/outputs")

    # ── Director's prompt ────────────────────────────────────────────────────
    # Paste your directors' current prompt below (between the triple-quotes).
    # This is injected as additional context into every answer generation call.
    # Leave blank if not yet available — the system works without it.
    director_prompt: str = os.getenv("DIRECTOR_PROMPT", "").strip() or ""
    # You can also set this via the .env file:
    #   DIRECTOR_PROMPT="[paste prompt here, use \n for line breaks]"

    def validate(self) -> None:
        if not self.openai_api_key:
            raise ValueError(
                "OPENAI_API_KEY is not set. "
                "Copy .env.example to .env and add your key."
            )
        for d in [
            self.source_guidance, self.source_prior_answers,
            self.source_client_data, self.source_company_profile,
            self.index_dir, self.templates_dir, self.output_dir,
        ]:
            d.mkdir(parents=True, exist_ok=True)

    @property
    def all_source_dirs(self) -> list[tuple[Path, str]]:
        """
        Returns list of (directory, namespace) tuples for ingestion.
        namespace is either 'factual' or 'rubric'.
        """
        return [
            (self.source_guidance,       "rubric"),   # Scoring methodology → rubric index
            (self.source_prior_answers,  "rubric"),   # Prior answers → rubric (few-shot examples)
            (self.source_client_data,    "factual"),  # Client data → factual index
            (self.source_company_profile,"factual"),  # Company profile → factual index
        ]


cfg = Config()
