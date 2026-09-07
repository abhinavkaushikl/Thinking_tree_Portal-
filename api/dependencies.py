"""
Dependency Injection — shared service instances.

WHY THIS EXISTS:
FastAPI's Depends() system injects shared services into route handlers.
This means:
- Services are created ONCE at startup (not per-request)
- All routes share the same Redis connection pool
- All routes share the same LLM semaphore
- Easy to swap for testing (inject mocks)

HOW IT CONNECTS:
┌─────────────────────────────────────────────┐
│  FastAPI startup (lifespan)                 │
│    │                                        │
│    ├── CacheService()     ← Redis pool      │
│    ├── SessionService()   ← uses cache      │
│    ├── LLMService()       ← uses cache      │
│    └── AgentOrchestrator()← uses llm        │
│                                             │
│  Route handler                              │
│    │                                        │
│    ├── Depends(get_session_service)          │
│    └── Depends(get_orchestrator)            │
│         └── already created, just returned  │
└─────────────────────────────────────────────┘
"""

import os

from utils.logger import get_logger

logger = get_logger(__name__)

from agents.graph import AgentOrchestrator
from services.cache_service import CacheService
from services.generation_service import GenerationService, create_pool
from services.auth import AuthRepository, AuthService
from services.explanation import ExplanationService
from services.llm_service import LLMService
from services.transcription_service import TranscriptionService
from services.session_service import SessionService
from utils.config_loader import load_config

_cache: CacheService | None = None
_session: SessionService | None = None
_llm: LLMService | None = None
_orchestrator: AgentOrchestrator | None = None
_generations: GenerationService | None = None
_explanation: ExplanationService | None = None
_transcription: TranscriptionService | None = None
_auth: AuthService | None = None
_pg_pool = None


async def init_services() -> None:
    global _cache, _session, _llm, _orchestrator, _generations, _explanation
    global _transcription, _auth, _pg_pool
    _cache = CacheService()
    _session = SessionService(_cache)
    _llm = LLMService(_cache)
    _orchestrator = AgentOrchestrator(_llm)
    # Shares the LLM service, and therefore its semaphore, retry and model
    # fallback chain — see LLMService.invoke_structured.
    _explanation = ExplanationService(_llm)

    # Local Whisper. Loading the weights takes ~11s, so it happens here at
    # startup and not on the first reader who presses the microphone.
    # Optional by design: if the model cannot be loaded the API still serves
    # everything else, and only the spoken-topic button goes quiet.
    try:
        _transcription = TranscriptionService()
    except Exception as e:
        logger.warning("Transcription unavailable, voice input disabled: %s", e)
        _transcription = None

    # Durable generation history. Optional by design: create_pool returns None
    # when PostgreSQL is unreachable, and the API still serves courses — only
    # the NLP pipeline goes quiet. Env var wins over config.yaml so deployments
    # do not have to edit a tracked file.
    config = load_config()
    pg = config.get("postgres", {})
    dsn = os.getenv("POSTGRES_URL") or pg.get("url")
    if dsn:
        _pg_pool = await create_pool(
            dsn,
            min_size=int(pg.get("min_size", 1)),
            max_size=int(pg.get("max_size", 5)),
        )
    _generations = GenerationService(_pg_pool)

    # Shares the pool with GenerationService and the Redis client with
    # everything else. Constructed even when the pool is None so the routes can
    # answer 503 cleanly rather than crashing on a missing dependency.
    _auth = AuthService(AuthRepository(_pg_pool), cache=_cache)


async def shutdown_services() -> None:
    if _pg_pool:
        await _pg_pool.close()
    if _cache:
        await _cache.close()


def get_cache() -> CacheService:
    return _cache


def get_session_service() -> SessionService:
    return _session


def get_llm() -> LLMService:
    return _llm


def get_orchestrator() -> AgentOrchestrator:
    return _orchestrator


def get_generation_service() -> GenerationService:
    return _generations


def get_explanation_service() -> ExplanationService:
    return _explanation


def get_transcription_service() -> TranscriptionService | None:
    return _transcription


def get_auth_service() -> AuthService:
    return _auth
