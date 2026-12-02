"""Application configuration loaded from environment variables and `.env`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DataBackend = Literal["mock", "doris"]
LLMProvider = Literal["gemini_api", "vertex_enterprise", "openai_compatible"]


def _default_fixtures_dir() -> Path:
    """Resolve the repository's default `data/fixtures` directory."""
    return Path(__file__).resolve().parents[2] / "data" / "fixtures"


def _default_eval_fixtures_dir() -> Path:
    """Resolve the repository's default `data/eval_fixtures` directory."""
    return Path(__file__).resolve().parents[2] / "data" / "eval_fixtures"


def _default_eval_dataset_path() -> Path:
    """Resolve the repository's default `data/eval_dataset.jsonl` file path."""
    return Path(__file__).resolve().parents[2] / "data" / "eval_dataset.jsonl"


def _default_benchmark_results_path() -> Path:
    """Resolve the repository's default `data/benchmark_results.json` file path."""
    return Path(__file__).resolve().parents[2] / "data" / "benchmark_results.json"


class Settings(BaseSettings):
    """Runtime settings for data backends, LLM providers, and safety limits."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Data reliability read-only backend
    data_backend: DataBackend = "mock"
    fixtures_dir: Path | None = None
    eval_fixtures_dir: Path | None = None
    eval_dataset_path: Path | None = None

    # Apache Doris read-only connection (MySQL protocol FE port 9030)
    doris_host: str = "localhost"
    doris_port: int = Field(default=9030, ge=1, le=65535)
    doris_user: str = "dq_readonly"
    doris_password: str = ""
    doris_database: str = "dq_platform"
    doris_query_timeout_sec: int = Field(default=15, ge=1, le=300)
    doris_max_rows: int = Field(default=500, ge=1, le=10000)

    # Operational app store (separate from warehouse DQ tables)
    app_database_url: str = "sqlite:///./dq_investigator.db"
    benchmark_results_path: Path | None = None
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # Model-agnostic LLM provider configuration
    llm_provider: LLMProvider = "gemini_api"
    llm_model: str = "gemini-4-hydrogen"
    gemini_api_key: str | None = None
    vertex_project: str | None = None
    vertex_location: str = "us-central1"
    openai_base_url: str | None = None
    openai_api_key: str | None = None

    # Agent execution & verification budgets
    max_tool_calls: int = Field(default=12, ge=1, le=100)
    max_verification_retries: int = Field(default=2, ge=0, le=10)
    agent_timeout_sec: int = Field(default=60, ge=5, le=600)

    @property
    def resolved_fixtures_dir(self) -> Path:
        """Return configured fixtures directory or the repository default."""
        return self.fixtures_dir if self.fixtures_dir is not None else _default_fixtures_dir()

    @property
    def resolved_eval_fixtures_dir(self) -> Path:
        """Return configured evaluation fixtures overlay directory or the repository default."""
        return (
            self.eval_fixtures_dir
            if self.eval_fixtures_dir is not None
            else _default_eval_fixtures_dir()
        )

    @property
    def resolved_eval_dataset_path(self) -> Path:
        """Return configured golden evaluation dataset JSONL path or the repository default."""
        return (
            self.eval_dataset_path
            if self.eval_dataset_path is not None
            else _default_eval_dataset_path()
        )

    @property
    def resolved_benchmark_results_path(self) -> Path:
        """Return configured benchmark results JSON path or the repository default."""
        return (
            self.benchmark_results_path
            if self.benchmark_results_path is not None
            else _default_benchmark_results_path()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance for application runtime."""
    return Settings()
