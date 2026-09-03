# Think Tree AI — Project Guide

## What This Project Is

AI-powered teaching assistant API. Generates structured, end-to-end courses on any topic at 3 levels (beginner/intermediate/pro). Built with FastAPI + LangGraph + Groq API + Redis.

## Quick Start

```bash
# 1. Start Redis
brew services start redis
# OR: docker compose up redis -d

# 2. Install deps
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

# 3. Run server
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4

# Or use the script
./run.sh

# API docs at http://localhost:8000/docs
```

## API Flow

```
POST /api/v1/sessions                      → Create session
POST /api/v1/sessions/{id}/topic           → Submit topic, get clarifying questions
POST /api/v1/sessions/{id}/clarify         → Submit answers + level, get full course
POST /api/v1/sessions/{id}/drill-down      → Expand a section, get detailed content
GET  /api/v1/sessions/{id}                 → Get session state
GET  /api/v1/health                        → Health check
```

## Project Structure

```
Think_tree.AI/
├── main.py                  # Entry point (3 lines, creates FastAPI app)
├── config.yaml              # All configuration
├── .env                     # GROQ_API_KEY, REDIS_URL
├── docker-compose.yaml      # Redis + App containers
├── Dockerfile               # Container build
├── api/
│   ├── app.py               # FastAPI factory + lifespan
│   ├── routes.py            # 6 REST endpoints
│   └── dependencies.py      # Service dependency injection
├── agents/
│   ├── state.py             # AgentState TypedDict
│   ├── nodes.py             # 4 async node functions (pure logic)
│   └── graph.py             # AgentOrchestrator (step management)
├── services/
│   ├── llm_service.py       # Async LLM + semaphore + cache-first
│   ├── cache_service.py     # Redis cache wrapper
│   └── session_service.py   # Redis session management
├── prompts/
│   └── templates.py         # Level-specific prompt templates
└── models/
    └── schemas.py           # Pydantic request/response models
```

## Key Architecture Decisions

- **Async everywhere** — `ainvoke()`, async Redis, FastAPI async handlers
- **Semaphore** — max 50 concurrent LLM calls (configurable in config.yaml)
- **Cache-first** — SHA256(prompt) as Redis key, 24h TTL, same question = instant
- **Session in Redis** — shared across workers, survives restarts, auto-expires
- **Dependency injection** — services created once at startup, injected via `Depends()`

## Conventions

- All agent nodes are async: `async def node(state, llm) -> state`
- Nodes are pure — no I/O, no side effects, only LLM calls + state transforms
- Every external call wrapped in try/except
- Cache failures are warnings, not errors (graceful degradation)
- Step validation on every endpoint (can't skip ahead)

## Adding a New Endpoint

1. Add request/response model in `models/schemas.py`
2. Add route in `api/routes.py`
3. If new agent logic needed, add async function in `agents/nodes.py`
4. Wire it in `agents/graph.py` AgentOrchestrator

## Documentation

- `ARCHITECTURE.md` — High-level + low-level system design
- `USERFLOW.md` — User journey (what clients see)
- `AGENTFLOW.md` — Agent internals (how nodes + prompts work)
