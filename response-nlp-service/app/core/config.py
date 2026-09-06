"""Application settings.

All configuration enters the process here and nowhere else. Modules import
``settings``; they never read ``os.environ`` directly. That keeps the set of
knobs enumerable — this file is the contract with the deployment environment.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="",
        extra="ignore",
        case_sensitive=False,
    )

    # --- service identity -----------------------------------------------
    service_name: str = "response-nlp-service"
    environment: Literal["local", "test", "staging", "production"] = "local"
    debug: bool = False

    # --- api -------------------------------------------------------------
    api_v1_prefix: str = "/api/v1"
    host: str = "0.0.0.0"
    port: int = 8001

    # --- database --------------------------------------------------------
    # Rendered by asyncpg. Kept as a DSN rather than five separate fields so
    # that a managed-Postgres connection string can be pasted in unchanged.
    database_url: PostgresDsn = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/response_nlp",
    )
    db_echo: bool = False
    db_pool_size: int = 10
    db_max_overflow: int = 5
    db_pool_timeout: int = 30
    # Recycle below any proxy/router idle timeout (PgBouncer, RDS Proxy) so the
    # pool never hands out a connection the server has already closed.
    db_pool_recycle: int = 1800
    db_connect_timeout: int = 10

    # --- redis -----------------------------------------------------------
    # Declared now, unused until the caching batch. Present so deployment
    # config does not have to change when that lands.
    redis_url: RedisDsn = Field(default="redis://localhost:6379/0")

    # --- llm -------------------------------------------------------------
    # Defaults to the mock so a fresh clone runs the whole pipeline with no
    # key and no network.
    llm_provider: Literal["mock", "openai"] = "mock"
    llm_api_key: str | None = None
    # OpenAI-compatible. Groq: https://api.groq.com/openai/v1
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    # Tried in order when the model above fails for a reason another model
    # could survive — a rate limit, a model outage, a 5xx. Comma-separated so
    # it can be set from a single environment variable.
    llm_fallback_models: str = ""
    # Candidates per request. A single generation yields 200+ candidates, and
    # asking one call to return 200 schema-valid objects both blows the
    # per-request token ceiling on smaller models and pushes them past the
    # length where they reliably hold to the JSON schema.
    llm_batch_size: int = 40
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    # Zero temperature: classification should be reproducible, not creative.
    llm_temperature: float = 0.0
    # The documented switch for letting the validator introduce terms that were
    # never in the candidate list. Off by default — see llm/base.py.
    llm_allow_expansion: bool = False
    llm_max_candidates: int = 100

    # --- events ----------------------------------------------------------
    # The in-process outbox consumer. Disable it to run consumers as separate
    # worker processes instead; the outbox is safe for many consumers at once
    # (claims use FOR UPDATE SKIP LOCKED).
    events_consumer_enabled: bool = True
    events_poll_interval_seconds: float = 1.0
    events_batch_size: int = 20
    # Events stuck in `publishing` this long are returned to the queue — the
    # recovery path for a consumer killed mid-delivery.
    events_stale_claim_seconds: int = 300

    # --- recovery --------------------------------------------------------
    recovery_enabled: bool = True
    recovery_interval_seconds: float = 60.0

    # --- retry -----------------------------------------------------------
    retry_max_attempts: int = 3
    retry_base_delay: float = 0.5
    retry_max_delay: float = 30.0

    # --- cache -----------------------------------------------------------
    cache_enabled: bool = True
    cache_ttl_seconds: int = 3600

    # --- logging ---------------------------------------------------------
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "console"] = "json"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sync_database_url(self) -> str:
        """psycopg-style URL.

        Alembic's autogenerate and offline mode run synchronously. Deriving the
        sync URL from the async one keeps a single source of truth instead of a
        second env var that can silently drift to a different database.
        """
        return str(self.database_url).replace("+asyncpg", "")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor.

    Settings are read once per process. The cache is also the seam tests use to
    inject an override — call ``get_settings.cache_clear()`` after patching env.
    """
    return Settings()


settings = get_settings()
