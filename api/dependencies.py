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

from agents.graph import AgentOrchestrator
from services.cache_service import CacheService
from services.generation_service import GenerationService, create_pool
from services.llm_service import LLMService
from services.session_service import SessionService
from utils.config_loader import load_config

_cache: CacheService | None = None
_session: SessionService | None = None
_llm: LLMService | None = None
_orchestrator: AgentOrchestrator | None = None
_generations: GenerationService | None = None
_pg_pool = None


async def init_services() -> None:
    global _cache, _session, _llm, _orchestrator, _generations, _pg_pool
    _cache = CacheService()
    _session = SessionService(_cache)
    _llm = LLMService(_cache)
    _orchestrator = AgentOrchestrator(_llm)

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
