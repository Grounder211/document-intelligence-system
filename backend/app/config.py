"""Central configuration. Every value comes from environment variables (prefix DOCINT_)."""
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCINT_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | staging | production
    data_dir: Path = Path("data")

    # Upload limits
    max_upload_bytes: int = 20 * 1024 * 1024
    max_docx_uncompressed_bytes: int = 100 * 1024 * 1024  # zip-bomb guard
    max_pdf_pages: int = 500
    max_csv_rows: int = 100_000
    csv_rows_per_page: int = 50

    max_documents_per_owner: int = 500

    # Extraction
    min_chars_per_pdf_page: int = 20  # below this a page is treated as "no text layer"
    ocr_enabled: bool = False

    # Invoice field extraction (local regex rules). DMY = day first for ambiguous dates like 03/04/2026.
    invoice_date_order: str = "DMY"
    structured_qa_enabled: bool = True  # answer totals/counts/invoice fields from SQL instead of RAG

    # Chunking (characters). Overlap keeps facts that straddle a boundary retrievable.
    chunk_size: int = 1000
    chunk_overlap: int = 150

    # Embeddings. Dimensions must match the model AND the pgvector column added in Phase 4.
    embedding_provider: str = "fastembed"  # fastembed (local) | hash (test-only)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384
    embedding_batch_size: int = 32
    model_cache_dir: Path = Path(".model_cache")

    # LLM (hosted Claude). The key is read from ANTHROPIC_API_KEY (env or .env); never hardcode it.
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")
    llm_provider: str = "anthropic"  # anthropic | gemini
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking_budget: int | None = None  # 2.5-era models: 0 disables thinking; 3.x models reject it
    gemini_price_in_per_mtok: float = 0.30  # USD estimate only; verify against current Google pricing
    gemini_price_out_per_mtok: float = 2.50
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "medium"  # low | medium | high | xhigh | max
    llm_max_tokens: int = 2048
    llm_refusal_fallback: bool = True  # server-side fallback if Claude's safety classifiers decline
    llm_price_in_per_mtok: float = 4.0  # USD, used for cost *estimates* only; keep in sync with provider pricing
    llm_price_out_per_mtok: float = 20.0

    # RAG
    guardrails_enabled: bool = True  # input/context/output guardrails; leave on
    rag_retrieval_k: int = 8  # candidates fetched from the vector index
    rag_context_k: int = 5  # chunks actually sent to the LLM
    rag_min_score: float = 0.55  # calibrated on synthetic docs: relevant >=0.63, unrelated <=0.50 (bge-small). Re-tune on real data.
    rag_max_context_chars: int = 12_000
    rag_max_question_chars: int = 2_000
    rerank_enabled: bool = False
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"

    # Storage backend: unset -> local SQLite (dev/tests); set -> Postgres + pgvector.
    database_url: str | None = None

    # Auth. "dev_header" trusts X-User-Id and is refused outside env=dev.
    auth_mode: str = "dev_header"  # dev_header | jwt
    jwt_secret: SecretStr | None = None  # Supabase legacy HS256 secret (>= 32 chars)
    jwt_jwks_url: str | None = None  # Supabase asymmetric keys: https://<project>.supabase.co/auth/v1/.well-known/jwks.json
    jwt_audience: str = "authenticated"
    jwt_issuer: str | None = None  # e.g. https://<project>.supabase.co/auth/v1

    # Abuse protection (per user, per process; use a shared store such as Redis if you run several replicas).
    rate_limit_ask_per_min: int = 20
    rate_limit_upload_per_min: int = 10
    langfuse_public_key: str | None = Field(default=None, validation_alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: SecretStr | None = Field(default=None, validation_alias="LANGFUSE_SECRET_KEY")
    langfuse_host: str | None = Field(default=None, validation_alias="LANGFUSE_HOST")
    cors_origins: list[str] = []  # explicit allow-list; empty = same-origin only

    @field_validator("jwt_issuer", "jwt_jwks_url", "database_url", mode="before")
    @classmethod
    def _empty_to_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v  # docker-compose passes unset vars as ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "docint.sqlite3"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
