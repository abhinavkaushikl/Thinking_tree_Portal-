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

from agents.graph import AgentOrchestrator
from services.cache_service import CacheService
from services.llm_service import LLMService
from services.session_service import SessionService

_cache: CacheService | None = None
_session: SessionService | None = None
_llm: LLMService | None = None
_orchestrator: AgentOrchestrator | None = None


async def init_services() -> None:
    global _cache, _session, _llm, _orchestrator
    _cache = CacheService()
    _session = SessionService(_cache)
    _llm = LLMService(_cache)
    _orchestrator = AgentOrchestrator(_llm)


async def shutdown_services() -> None:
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
