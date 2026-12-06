"""
config.py - Centralised application configuration
============================================================
All environment-driven settings live here as a single frozen
dataclass. Nothing else in the codebase calls os.getenv().

Why: scattered os.getenv() calls make it impossible to know what
the app actually needs to boot, and typos silently become None.
This module fails loudly at startup instead.
============================================================
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _str(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


DEFAULT_PUBLIC_SUPABASE_URL = "https://fjxcodwybhfvejbuenly.supabase.co"
DEFAULT_PUBLIC_SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6ImZqeGNvZHd5YmhmdmVqYnVlbmx5Iiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODczMzk3MDUsImV4cCI6MjEwMjkxNTcwNX0."
    "MzKpkw27xdjPagomVhnLhZCl6fib5eWGqJld4V78fPU"
)


RETIRED_MODEL_REPLACEMENTS = {
    "openai/gpt-oss-20b:free": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "nvidia/nemotron-nano-9b-v2:free": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
}


def _model(name: str, default: str) -> str:
    value = _str(name, default)
    return RETIRED_MODEL_REPLACEMENTS.get(value, value)


class ConfigError(RuntimeError):
    """Raised when the environment is missing something the app cannot run without."""


@dataclass(frozen=True)
class Settings:
    # --- Flask ---
    secret_key: str = field(default_factory=lambda: _str("FLASK_SECRET_KEY"))
    debug: bool = field(default_factory=lambda: _bool("FLASK_DEBUG", False))
    port: int = field(default_factory=lambda: _int("PORT", _int("FLASK_PORT", 5000)))
    host: str = field(default_factory=lambda: _str("FLASK_HOST", "127.0.0.1"))
    cors_origins: str = field(default_factory=lambda: _str("CORS_ORIGINS", ""))

    # --- Data backend: "supabase" or "sqlite" ---
    db_backend: str = field(default_factory=lambda: _str("DB_BACKEND", "auto").lower())
    supabase_url: str = field(
        default_factory=lambda: _str(
            "SUPABASE_URL",
            DEFAULT_PUBLIC_SUPABASE_URL if os.getenv("VERCEL") else "",
        )
    )
    supabase_key: str = field(
        default_factory=lambda: _str(
            "SUPABASE_KEY",
            DEFAULT_PUBLIC_SUPABASE_ANON_KEY if os.getenv("VERCEL") else "",
        )
    )
    # Optional. Set this after running database/lockdown_writes.sql, which
    # makes the anon key read-only. The service role bypasses RLS, so it
    # must never leave the server environment.
    supabase_service_key: str = field(
        default_factory=lambda: _str("SUPABASE_SERVICE_KEY")
    )
    sqlite_path: str = field(
        default_factory=lambda: _str("SQLITE_PATH", str(BASE_DIR / "data" / "karachi.db"))
    )

    # --- Scraping ---
    # Serverless functions have tight execution windows, so default to 1 page
    # per feed (~25-50 listings) with short timeouts when running on Vercel.
    scrape_delay: float = field(
        default_factory=lambda: _float("SCRAPE_DELAY", 0.2 if os.getenv("VERCEL") else 1.5)
    )
    scrape_max_pages: int = field(
        default_factory=lambda: _int("SCRAPE_MAX_PAGES", 1 if os.getenv("VERCEL") else 3)
    )
    scrape_timeout: int = field(
        default_factory=lambda: _int("SCRAPE_TIMEOUT", 7 if os.getenv("VERCEL") else 25)
    )
    # How old cached listing data may be before a background refresh is queued.
    data_max_age_hours: int = field(default_factory=lambda: _int("DATA_MAX_AGE_HOURS", 24))
    # Block the request while scraping when we have no data at all for an area.
    scrape_on_miss: bool = field(default_factory=lambda: _bool("SCRAPE_ON_MISS", True))

    # --- AI (OpenRouter) ---
    openrouter_key: str = field(default_factory=lambda: _str("OPENROUTER_API_KEY"))
    openrouter_model: str = field(
        default_factory=lambda: _model(
            "OPENROUTER_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        )
    )
    openrouter_fallback_model: str = field(
        default_factory=lambda: _model(
            "OPENROUTER_FALLBACK_MODEL", "nvidia/nemotron-3-ultra-550b-a55b:free"
        )
    )
    # Bulk extraction is a different job from short analysis: it needs a
    # fast model that reliably emits structured JSON arrays.
    openrouter_extract_model: str = field(
        default_factory=lambda: _model(
            "OPENROUTER_EXTRACT_MODEL", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
        )
    )
    openrouter_timeout: int = field(default_factory=lambda: _int("OPENROUTER_TIMEOUT", 45))
    openrouter_extract_timeout: int = field(
        default_factory=lambda: _int("OPENROUTER_EXTRACT_TIMEOUT", 180)
    )
    ai_enabled: bool = field(default_factory=lambda: _bool("AI_ENABLED", True))

    # --- Rate limiting ---
    rate_limit_enabled: bool = field(default_factory=lambda: _bool("RATE_LIMIT_ENABLED", True))
    rate_limit_per_minute: int = field(default_factory=lambda: _int("RATE_LIMIT_PER_MINUTE", 30))

    @property
    def has_supabase(self) -> bool:
        return bool(self.supabase_url and (self.supabase_key or self.supabase_service_key))

    @property
    def supabase_write_key(self) -> str:
        """
        Key the server uses to talk to Supabase.

        Prefers the service-role key when present, so write access keeps
        working after the anon key has been locked down to read-only.
        """
        return self.supabase_service_key or self.supabase_key

    @property
    def has_ai(self) -> bool:
        return bool(self.ai_enabled and self.openrouter_key)

    @property
    def resolved_backend(self) -> str:
        """Which storage backend to actually use."""
        if self.db_backend in {"supabase", "sqlite"}:
            return self.db_backend
        return "supabase" if self.has_supabase else "sqlite"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def validate(self) -> list[str]:
        """
        Returns a list of human-readable warnings. Raises ConfigError only
        for problems that make the app genuinely unrunnable.
        """
        warnings: list[str] = []

        if self.resolved_backend == "supabase" and not self.has_supabase:
            raise ConfigError(
                "DB_BACKEND=supabase but SUPABASE_URL / SUPABASE_KEY are not set.\n"
                "Set both in .env, or use DB_BACKEND=sqlite for a local database."
            )

        if not self.debug:
            if not self.secret_key:
                raise ConfigError(
                    "FLASK_SECRET_KEY must be set when FLASK_DEBUG is off.\n"
                    "Generate one with: python -c \"import secrets; print(secrets.token_hex(32))\""
                )
            if len(self.secret_key) < 32:
                warnings.append("FLASK_SECRET_KEY is shorter than 32 chars; generate a longer one.")
            if self.cors_origins == "*":
                warnings.append("CORS_ORIGINS=* in production allows any site to call your API.")

        if not self.has_ai:
            warnings.append("OPENROUTER_API_KEY not set. AI features disabled; rule-based analysis in use.")

        return warnings


settings = Settings()

# In debug or serverless environments with no key set, generate an ephemeral
# key rather than crashing startup (this app does not store user sessions).
if not settings.secret_key and (settings.debug or os.getenv("VERCEL")):
    object.__setattr__(settings, "secret_key", secrets.token_hex(32))
