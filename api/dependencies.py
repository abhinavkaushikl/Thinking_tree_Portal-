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

Lazy initialization: init_services() is idempotent. It runs once via lifespan
(local dev) or on the first request (Vercel serverless). Either way, every
getter awaits it so services are always ready when a route needs them.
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
from services.learning_memory_service import LearningMemoryService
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
_learning_memory: LearningMemoryService | None = None
_pg_pool = None
_initialized = False


async def init_services() -> None:
    """Initialize all services. Idempotent — safe to call from lifespan AND getters."""
    global _cache, _session, _llm, _orchestrator, _generations, _explanation
    global _transcription, _auth, _learning_memory, _pg_pool, _initialized

    if _initialized:
        return

    _cache = CacheService()
    try:
        _llm = LLMService(_cache)
        _orchestrator = AgentOrchestrator(_llm)
        _explanation = ExplanationService(_llm)
    except Exception as e:
        logger.warning("LLM services unavailable: %s", e)
        _llm = None
        _orchestrator = None
        _explanation = None

    try:
        _transcription = TranscriptionService()
    except Exception as e:
        logger.warning("Transcription unavailable, voice input disabled: %s", e)
        _transcription = None

    config = load_config()
    pg = config.get("postgres", {})
    dsn = os.getenv("POSTGRES_URL") or pg.get("url")
    if dsn:
        try:
            _pg_pool = await create_pool(
                dsn,
                min_size=int(pg.get("min_size", 1)),
                max_size=int(pg.get("max_size", 5)),
            )
        except Exception as e:
            logger.warning("PostgreSQL unavailable: %s", e)
            _pg_pool = None
    _generations = GenerationService(_pg_pool)
    _session = SessionService(_cache, _pg_pool)
    _learning_memory = LearningMemoryService(_pg_pool)
    _auth = AuthService(AuthRepository(_pg_pool), cache=_cache)

    _initialized = True


async def shutdown_services() -> None:
    if _pg_pool:
        await _pg_pool.close()
    if _cache:
        await _cache.close()


async def get_cache() -> CacheService:
    await init_services()
    return _cache


async def get_session_service() -> SessionService:
    await init_services()
    return _session


async def get_llm() -> LLMService:
    await init_services()
    return _llm


async def get_orchestrator() -> AgentOrchestrator:
    await init_services()
    return _orchestrator


async def get_generation_service() -> GenerationService:
    await init_services()
    return _generations


async def get_explanation_service() -> ExplanationService:
    await init_services()
    return _explanation


async def get_transcription_service() -> TranscriptionService | None:
    await init_services()
    return _transcription


async def get_auth_service() -> AuthService:
    await init_services()
    return _auth


async def get_learning_memory_service() -> LearningMemoryService:
    await init_services()
    return _learning_memory
