# Stateful learning memory

Authenticated learning sessions retain durable structured memory in PostgreSQL.
Redis continues to hold the active workflow state and derived cache only.

```text
Frontend
   -> FastAPI + authenticated user cookie
   -> Redis session state
   -> LangGraph response generation
   -> best-effort LearningMemoryService
   -> PostgreSQL sessions, concepts, learning_events, user_concepts
```

The feature does not use embeddings or semantic search. Concepts are normalized
deterministically, linked to existing generation/concept rows, and scored with
the isolated mastery rules in `services/mastery_service.py`. Memory failures
are logged and do not fail a generated lesson.
# Think Tree AI — System Design Document

## Table of Contents
1. [High-Level Architecture](#high-level-architecture)
2. [Low-Level Architecture](#low-level-architecture)
3. [Component Deep Dives](#component-deep-dives)
4. [Data Flow](#data-flow)
5. [Scaling Strategy](#scaling-strategy)

---

## High-Level Architecture

### What the system does
A user sends a topic → the system asks smart questions → assesses their level → generates a tailored course → allows drilling into sections. All via REST API.

### The Big Picture

```
┌─────────────────────────────────────────────────────────────────┐
│                        CLIENTS                                   │
│   React App / Mobile App / CLI / Postman / Any HTTP Client       │
└──────────────────────────┬──────────────────────────────────────┘
                           │ HTTP/REST
                           ▼
┌──────────────────────────────────────────────────────────────────┐
│                     LOAD BALANCER                                 │
│              (Nginx / AWS ALB / k8s Ingress)                     │
└──────────────────────────┬──────────────────────────────────────┘
                           │
          ┌────────────────┼────────────────┐
          ▼                ▼                ▼
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│   Worker 1   │  │   Worker 2   │  │   Worker 3   │
│   (Uvicorn)  │  │   (Uvicorn)  │  │   (Uvicorn)  │
│              │  │              │  │              │
│  FastAPI     │  │  FastAPI     │  │  FastAPI     │
│  + Async     │  │  + Async     │  │  + Async     │
│  Event Loop  │  │  Event Loop  │  │  Event Loop  │
└──────┬───────┘  └──────┬───────┘  └──────┬───────┘
       │                 │                 │
       └────────┬────────┴────────┬────────┘
                │                 │
         ┌──────▼──────┐  ┌──────▼──────┐
         │    Redis     │  │   Groq API  │
         │  (Sessions   │  │   (LLM)     │
         │   + Cache)   │  │             │
         └─────────────┘  └─────────────┘
```

### Component Roles

| Component | Role | Why it exists |
|-----------|------|---------------|
| **FastAPI** | HTTP server, request routing, validation | Async framework, auto-generates API docs |
| **Uvicorn Workers** | Run multiple copies of the app in parallel | 1 worker = 1 event loop = hundreds of concurrent requests |
| **Redis** | Session storage + LLM response cache | Shared state across workers, survives restarts |
| **Groq API** | LLM inference (generates questions, courses) | External AI service |
| **Async Semaphore** | Controls max concurrent LLM calls | Prevents overwhelming the API |

---

## Low-Level Architecture

### Project Structure & Responsibility

```
Think_tree.AI/
│
├── main.py                         # 3 lines. Creates FastAPI app.
│                                    # uvicorn imports this.
│
├── api/                            # ── HTTP LAYER ──
│   ├── app.py                      # App factory + lifespan (startup/shutdown)
│   │                               # Creates: FastAPI, CORS, error handler
│   │
│   ├── routes.py                   # 6 endpoints, each = 1 agent step
│   │                               # Validates input, calls orchestrator,
│   │                               # saves state, returns response
│   │
│   └── dependencies.py             # Dependency injection container
│                                    # Creates services ONCE at startup,
│                                    # injects into route handlers
│
├── agents/                         # ── AGENT LAYER ──
│   ├── state.py                    # AgentState TypedDict
│   │                               # The data contract flowing through nodes
│   │
│   ├── nodes.py                    # 4 async functions (pure logic, no I/O):
│   │                               #   clarify_topic()   → LLM asks questions
│   │                               #   assess_level()    → LLM confirms level
│   │                               #   generate_course() → LLM creates course
│   │                               #   drill_down()      → LLM expands section
│   │
│   └── graph.py                    # AgentOrchestrator class
│                                    # Wires nodes together, manages transitions
│                                    # Defines valid step order
│
├── services/                       # ── SERVICE LAYER ──
│   ├── llm_service.py              # Async LLM with:
│   │                               #   - Semaphore (max 50 concurrent)
│   │                               #   - Cache-first (Redis before LLM)
│   │                               #   - SHA256 cache keys
│   │
│   ├── cache_service.py            # Redis wrapper:
│   │                               #   - get/set with TTL
│   │                               #   - Graceful failure (cache miss ≠ error)
│   │
│   └── session_service.py          # Session manager:
│                                    #   - create → UUID + initial state
│                                    #   - get/update → JSON in Redis
│                                    #   - Auto-expire after TTL
│
├── prompts/                        # ── PROMPT LAYER ──
│   └── templates.py                # 5 prompt templates:
│                                    #   CLARIFICATION (ask questions)
│                                    #   LEVEL_ASSESSMENT (detect level)
│                                    #   COURSE_GENERATION × 3 levels
│                                    #   DRILL_DOWN (expand section)
│
├── models/                         # ── DATA LAYER ──
│   └── schemas.py                  # Pydantic models:
│                                    #   Request: TopicRequest, ClarifyRequest, etc.
│                                    #   Response: SessionResponse, CourseResponse, etc.
│                                    #   Validates ALL input automatically
│
├── utils/                          # ── UTILITIES ──
│   ├── logger.py                   # Structured logging
│   └── config_loader.py           # YAML config with caching
│
├── config.yaml                     # All configuration in one place
├── .env                            # Secrets (API key)
├── docker-compose.yaml             # Redis + App containers
├── Dockerfile                      # Container build
└── requirements.txt                # Dependencies
```

### Request Lifecycle (Low-Level)

What happens when a client calls `POST /api/v1/sessions/{id}/topic`:

```
1. CLIENT sends HTTP POST
   │
   ▼
2. UVICORN receives connection (async, non-blocking)
   │  - Does NOT spawn a thread per request
   │  - Event loop handles thousands of connections
   │
   ▼
3. FASTAPI route matched: submit_topic()
   │
   ▼
4. DEPENDENCY INJECTION
   │  Depends(get_session_service) → returns shared SessionService
   │  Depends(get_orchestrator)    → returns shared AgentOrchestrator
   │
   ▼
5. PYDANTIC VALIDATION
   │  TopicRequest(topic="transformers")
   │  If invalid → 422 response immediately (never hits logic)
   │
   ▼
6. SESSION LOAD
   │  session_svc.get(session_id)
   │  → Redis GET "session:{uuid}"
   │  → JSON.parse → dict
   │  If not found → 404
   │  If wrong step → 400
   │
   ▼
7. AGENT NODE EXECUTION
   │  orchestrator.handle_topic(state, topic)
   │    → clarify_topic(state, llm)
   │      │
   │      ▼
   │  LLM SERVICE
   │    a. Cache check: Redis GET "llm:{sha256}"
   │       → If HIT: return cached response (0ms LLM cost)
   │       → If MISS: continue
   │    b. Semaphore acquire (wait if 50 already running)
   │    c. await llm.ainvoke(messages)
   │       → Non-blocking HTTP call to Groq API
   │       → Event loop handles other requests while waiting
   │    d. Semaphore release
   │    e. Cache store: Redis SET "llm:{sha256}" with TTL
   │    f. Return response string
   │
   ▼
8. SESSION SAVE
   │  session_svc.update(session_id, new_state)
   │  → Redis SET "session:{uuid}" → JSON string
   │
   ▼
9. RESPONSE
   │  ClarifyResponse(session_id, step, topic, questions, levels)
   │  → Pydantic serializes to JSON
   │  → FastAPI sends HTTP 200
   │
   ▼
10. CLIENT receives JSON response
```

---

## Component Deep Dives

### Async Event Loop — Why It Matters

```
SYNC (old version):                    ASYNC (new version):
─────────────────                      ─────────────────────

Request A ████████████████ (3 sec)     Request A ██░░░░░░░░░░██ (3 sec)
Request B          ████████████████    Request B   ██░░░░░░░░██
Request C                   ████████   Request C     ██░░░░░░██
                                       Request D       ██░░░░██
Total: 9 seconds for 3 requests        Request E         ██░░██

█ = CPU work (microseconds)            Total: ~3 sec for 5 requests!
░ = Waiting for LLM (milliseconds)
                                       While A waits for LLM response,
A blocks B, B blocks C.               B, C, D, E all start their LLM calls.
                                       Event loop multiplexes everything.
```

### Redis — Two Roles

```
ROLE 1: SESSION STORE                 ROLE 2: LLM CACHE
─────────────────────                 ────────────────────

Key:   "session:{uuid}"              Key:   "llm:{sha256(prompt)}"
Value: JSON state dict                Value: LLM response string
TTL:   3600 sec (1 hour)             TTL:   86400 sec (24 hours)

Purpose:                              Purpose:
- Share state across workers          - Skip LLM call for repeated prompts
- Survive process restarts            - "teach me transformers" + beginner
- Auto-cleanup old sessions             = same cache key every time
                                      - Second user gets instant response
```

### Semaphore — Concurrency Control

```
Without semaphore:                    With semaphore (max=50):
──────────────────                    ─────────────────────────

5000 requests arrive                  5000 requests arrive
  → 5000 LLM calls simultaneously      → 50 LLM calls at a time
  → API rate limited / crashes          → 4950 wait in queue
  → Errors everywhere                   → Steady, controlled throughput
                                        → No API errors
```

### Dependency Injection — Service Sharing

```
WITHOUT DI:                           WITH DI (FastAPI Depends):
───────────                           ──────────────────────────

Every request creates:                Startup creates ONCE:
  CacheService()   ← new conn          cache = CacheService()
  SessionService() ← new conn          session = SessionService(cache)
  LLMService()     ← new conn          llm = LLMService(cache)
                                        orchestrator = AgentOrchestrator(llm)
1000 requests = 3000 connections
                                      Every request REUSES:
                                        Depends(get_orchestrator)
                                          → returns same instance

                                      1000 requests = 1 connection pool
```

---

## Data Flow

### Complete User Journey (API Calls)

```
CLIENT                           SERVER                          REDIS           GROQ
  │                                │                               │               │
  │  POST /sessions                │                               │               │
  │ ─────────────────────────────► │                               │               │
  │                                │  UUID = uuid4()               │               │
  │                                │  ─── SET session:{id} ──────► │               │
  │  ◄── {session_id, step:"topic"}│                               │               │
  │                                │                               │               │
  │  POST /sessions/{id}/topic     │                               │               │
  │  {topic: "transformers"}       │                               │               │
  │ ─────────────────────────────► │                               │               │
  │                                │  ─── GET session:{id} ──────► │               │
  │                                │  ◄── state ─────────────────  │               │
  │                                │                               │               │
  │                                │  ─── GET llm:{hash} ────────► │               │
  │                                │  ◄── MISS ──────────────────  │               │
  │                                │                               │               │
  │                                │  ─── ainvoke(clarify) ──────────────────────► │
  │                                │  ◄── questions ─────────────────────────────  │
  │                                │                               │               │
  │                                │  ─── SET llm:{hash} ────────► │               │
  │                                │  ─── SET session:{id} ──────► │               │
  │  ◄── {questions, levels}       │                               │               │
  │                                │                               │               │
  │  POST /sessions/{id}/clarify   │                               │               │
  │  {answers, level:"beginner"}   │                               │               │
  │ ─────────────────────────────► │                               │               │
  │                                │  ─── GET session:{id} ──────► │               │
  │                                │                               │               │
  │                                │  ─── ainvoke(assess) ───────────────────────► │
  │                                │  ◄── level confirmed ───────────────────────  │
  │                                │                               │               │
  │                                │  ─── ainvoke(generate) ─────────────────────► │
  │                                │  ◄── full course ───────────────────────────  │
  │                                │                               │               │
  │                                │  ─── SET session:{id} ──────► │               │
  │  ◄── {course content}          │                               │               │
  │                                │                               │               │
  │  POST /sessions/{id}/drill-down│                               │               │
  │  {section: "Module 3"}         │                               │               │
  │ ─────────────────────────────► │                               │               │
  │                                │  ─── GET llm:{hash} ────────► │               │
  │                                │  ◄── HIT (cached!) ─────────  │               │
  │  ◄── {detailed content}        │  (no LLM call needed!)        │               │
  │                                │                               │               │
```

---

## Scaling Strategy

### Horizontal Scaling Path

```
STAGE 1: Single Machine (current)
──────────────────────────────────
  Uvicorn (4 workers) + Redis (local)
  Capacity: ~200 req/sec
  Cost: $0 (local dev)

STAGE 2: Docker Compose
──────────────────────────────────
  docker compose up --scale api=4
  4 containers × 4 workers = 16 event loops
  Capacity: ~800 req/sec

STAGE 3: Kubernetes
──────────────────────────────────
  ┌─────────────────────────────────────────┐
  │  k8s Cluster                            │
  │                                         │
  │  Deployment: think-tree-api             │
  │    replicas: 10                         │
  │    resources:                           │
  │      cpu: 1                             │
  │      memory: 512Mi                      │
  │                                         │
  │  10 pods × 4 workers = 40 event loops   │
  │  Each event loop: ~50 concurrent conns  │
  │  Total: ~2000 concurrent LLM calls      │
  │                                         │
  │  + Redis Cluster (3 nodes)              │
  │  + HPA (auto-scale on CPU/memory)       │
  │                                         │
  │  Capacity: ~5,000 req/sec               │
  └─────────────────────────────────────────┘

STAGE 4: Global
──────────────────────────────────
  Multiple k8s clusters across regions
  + CDN for cached responses
  + Redis Cluster with read replicas
  Capacity: ~50,000+ req/sec
```

### What makes each layer scalable

| Layer | Scaling mechanism |
|-------|------------------|
| **API** | Add more Uvicorn workers or Kubernetes pods |
| **Sessions** | Redis handles millions of keys; add read replicas |
| **Cache** | Same Redis; cache hits eliminate LLM calls entirely |
| **LLM** | Semaphore prevents overload; can add multiple API keys |
| **Network** | Async I/O means each worker handles 100s of connections |
