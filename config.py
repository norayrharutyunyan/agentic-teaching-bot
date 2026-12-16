"""Central configuration. Every secret comes from environment variables (.env), never from code."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # Telegram
    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))

    # Local LLM (vLLM or llama.cpp server, both OpenAI-compatible)
    llm_backend: str = field(default_factory=lambda: os.getenv("LLM_BACKEND", "llamacpp"))
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "http://localhost:8080/v1"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", "not-needed"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "local-model"))
    llm_timeout: float = field(default_factory=lambda: _float("LLM_TIMEOUT", 300.0))
    llm_json_mode: bool = field(default_factory=lambda: _bool("LLM_JSON_MODE", True))
    # Rough budget for how much slide text goes into one prompt (characters, ~4 chars/token)
    max_context_chars: int = field(default_factory=lambda: _int("MAX_CONTEXT_CHARS", 12000))

    # Web search
    search_provider: str = field(default_factory=lambda: os.getenv("SEARCH_PROVIDER", "duckduckgo"))
    tavily_api_key: str = field(default_factory=lambda: os.getenv("TAVILY_API_KEY", ""))
    search_results_per_query: int = field(default_factory=lambda: _int("SEARCH_RESULTS_PER_QUERY", 5))

    # Email (SMTP)
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: _int("SMTP_PORT", 587))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.getenv("SMTP_FROM", "") or os.getenv("SMTP_USER", ""))
    smtp_use_ssl: bool = field(default_factory=lambda: _bool("SMTP_USE_SSL", False))
    email_dry_run: bool = field(default_factory=lambda: _bool("EMAIL_DRY_RUN", False))

    # Files
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", BASE_DIR / "data")))
    max_file_mb: int = field(default_factory=lambda: _int("MAX_FILE_MB", 20))

    @property
    def uploads_dir(self) -> Path:
        p = self.data_dir / "uploads"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def outputs_dir(self) -> Path:
        p = self.data_dir / "outputs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def logs_dir(self) -> Path:
        p = self.data_dir / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


settings = Settings()
