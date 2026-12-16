"""Application configuration using Pydantic Settings."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve backend/ directory reliably regardless of where uvicorn or pytest is launched.
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Centralized, environment-driven configuration for IQBAL AI."""

    model_config = SettingsConfigDict(
        env_file=str(DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    # Application
    APP_ENV: Literal["development", "staging", "production"] = "development"
    APP_NAME: str = "IQBAL AI"
    API_V1_PREFIX: str = "/api/v1"
    LOG_LEVEL: str = "INFO"
    CORS_ALLOWED_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # MongoDB (PyMongo AsyncMongoClient)
    MONGODB_URI: str = Field(default="mongodb://127.0.0.1:27017", repr=False)
    MONGODB_DB_NAME: str = "iqbal_ai"
    MONGODB_SERVER_SELECTION_TIMEOUT_MS: int = 3000
    MONGODB_CONNECT_TIMEOUT_MS: int = 3000

    # Firebase Authentication & One-Time Owner Bootstrap
    FIREBASE_PROJECT_ID: str = "iqbal-ai-local"
    # Safety guard: ensure emulator host is never enabled in production
    FIREBASE_AUTH_EMULATOR_HOST: str = ""
    BOOTSTRAP_OWNER_FIREBASE_UID: str = ""

    # Google Gemini API (google-genai)
    GEMINI_API_KEY: str = Field(default="", repr=False)
    LLM_MODEL: str = "gemini-3.5-flash-lite"
    LLM_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0, le=300.0)
    LLM_MAX_HISTORY_MESSAGES: int = Field(default=20, ge=1, le=100)

    # Configurable Embedding & Local RAG Retrieval (MongoDB + NumPy)
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_MODEL_VERSION: str = "1"
    EMBEDDING_DIMENSIONS: int = Field(default=768, ge=64, le=4096)
    EMBEDDING_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0.0, le=300.0)
    EMBEDDING_BATCH_SIZE: int = Field(default=32, ge=1, le=100)
    RAG_TOP_K: int = Field(default=5, ge=1, le=50)
    RAG_MIN_SIMILARITY_SCORE: float = Field(default=0.25, ge=-1.0, le=1.0)
    RAG_MAX_CANDIDATE_CHUNKS: int = Field(default=5000, ge=100, le=50000)

    # Local per-user chat rate safeguard (full distributed limiting in Phase 5)
    CHAT_RATE_LIMIT_REQUESTS: int = Field(default=20, ge=1, le=1000)
    CHAT_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)

    # Knowledge Ingestion & Deterministic Chunking (Milestone 2.3)
    KNOWLEDGE_MAX_UPLOAD_BYTES: int = Field(default=5_242_880, ge=1024, le=52_428_800)
    KNOWLEDGE_MAX_PDF_PAGES: int = Field(default=200, ge=1, le=2000)
    KNOWLEDGE_MAX_EXTRACTED_CHARS: int = Field(
        default=1_000_000, ge=1000, le=5_000_000
    )
    KNOWLEDGE_EXTRACTION_TIMEOUT_SECONDS: float = Field(
        default=15.0, gt=0.0, le=120.0
    )
    KNOWLEDGE_CHUNK_SIZE_CHARS: int = Field(default=1000, ge=200, le=4000)
    KNOWLEDGE_CHUNK_OVERLAP_CHARS: int = Field(default=150, ge=0, le=1000)
    KNOWLEDGE_MAX_CHUNKS_PER_DOCUMENT: int = Field(default=500, ge=1, le=5000)
    KNOWLEDGE_RATE_LIMIT_REQUESTS: int = Field(default=20, ge=1, le=1000)
    KNOWLEDGE_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, ge=1, le=3600)

    @field_validator("API_V1_PREFIX")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API prefix starts with '/' and has no trailing '/'."""
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            cleaned = f"/{cleaned}"
        return cleaned.rstrip("/") or "/api/v1"

    @field_validator("LLM_MODEL")
    @classmethod
    def validate_llm_model(cls, value: str) -> str:
        """Ensure LLM_MODEL is non-empty after stripping whitespace."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("LLM_MODEL must not be empty.")
        return cleaned

    @field_validator("EMBEDDING_MODEL", "EMBEDDING_MODEL_VERSION")
    @classmethod
    def validate_non_empty_embedding_setting(cls, value: str, info) -> str:
        """Ensure embedding model identifier and version are non-empty."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"{info.field_name} must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Block insecure emulator, project ID, and CORS settings in production."""
        if self.APP_ENV == "production":
            if self.FIREBASE_AUTH_EMULATOR_HOST.strip():
                raise ValueError(
                    "FIREBASE_AUTH_EMULATOR_HOST must not be set in production."
                )
            project_id = self.FIREBASE_PROJECT_ID.strip()
            if not project_id or project_id == "iqbal-ai-local":
                raise ValueError(
                    "FIREBASE_PROJECT_ID must be explicitly configured (cannot be empty or 'iqbal-ai-local') in production."
                )
            origins = self.cors_origins_list
            if not origins:
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must not be empty in production."
                )
            if "*" in origins:
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must not contain wildcard '*' in production."
                )
        if self.KNOWLEDGE_CHUNK_OVERLAP_CHARS >= self.KNOWLEDGE_CHUNK_SIZE_CHARS:
            raise ValueError(
                "KNOWLEDGE_CHUNK_OVERLAP_CHARS must be strictly less than KNOWLEDGE_CHUNK_SIZE_CHARS."
            )
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS origins into a clean list."""
        return [
            origin.strip()
            for origin in self.CORS_ALLOWED_ORIGINS.split(",")
            if origin.strip()
        ]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
