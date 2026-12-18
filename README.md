<a id="top"></a>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/banner-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/banner-light.svg">
    <img alt="Think Tree AI — a topic enters as a seed; the tree grows through clarifying questions and a level check into a leveled course of modules, and any module can be drilled into for a deeper branch." src="assets/banner-dark.svg" width="100%">
  </picture>
</p>

<p align="center">
  <img src="assets/badges/agents.svg" height="20" alt="LangGraph, 4 nodes">
  <img src="assets/badges/model.svg" height="20" alt="Groq">
  <img src="assets/badges/concepts.svg" height="20" alt="NLP service with pgvector">
  <img src="assets/badges/frontend.svg" height="20" alt="Next.js and React Three Fiber">
  <img src="assets/badges/cache.svg" height="20" alt="Redis 24h cache">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#the-web-app">Web app</a> ·
  <a href="#how-a-course-grows">Agent flow</a> ·
  <a href="#the-response-nlp-service">NLP service</a> ·
  <a href="#database">Database</a> ·
  <a href="#authentication-deployment">Auth deployment</a> ·
  <a href="#scaling">Scaling</a>
</p>

Think Tree AI is a portal for deep-drill knowledge: give it any topic, it asks a couple of sharp
clarifying questions, assesses your level, and grows a complete structured course — then any
module can be drilled into for a deeper branch, as many times as you like. The API is a
**stateful, graph-based agent** (LangGraph, not a prompt chain) on FastAPI + Groq + Redis; the
frontend is a Next.js app that renders the exploration itself as a force-simulated, growing tree
over a starfield.

<table width="100%">
<tr>
<td width="25%" valign="top">

**Asks before it guesses**

Clarifying questions and a level check (beginner / intermediate / pro) run before a single
module is generated, so the course matches what you actually asked for.

</td>
<td width="25%" valign="top">

**Non-linear exploration**

Drill into any module, in any order, as many times as you want. Cache-first, so the same
drill-down twice costs nothing.

</td>
<td width="25%" valign="top">

**The tree is the UI**

The frontend doesn't list the course — it grows it, as a force-simulated knowledge tree, then
drops the whole WebGL layer for a quiet reading surface.

</td>
<td width="25%" valign="top">

**A vocabulary that compounds**

A companion service extracts concepts from every generation into a canonical,
cross-session vocabulary you can explore and link back into.

</td>
</tr>
</table>

## How a course grows

Four async nodes, wired by LangGraph, each one a Groq call (or none):

```
topic_intake
     │
     ▼
  clarify ──────► Groq #1
     │
     ▼
assess_level ───► Groq #2
     │
     ▼
generate_course ► Groq #3
     │
     ▼
present_course
     │
     ▼
post_course ──┬──► drill_down ──► Groq #4 ──┐
              │                             │
              ├──► new topic                │
              │                             │
              └──► END          ◄───────────┘
```

| Node | Role | Uses LLM? |
|---|---|---|
| `topic_intake` | Collects the topic from the user | No |
| `clarify` | Generates clarifying questions, collects answers | Yes |
| `assess_level` | Presents level options, LLM confirms the assessment | Yes |
| `generate_course` | Generates the full course structure | Yes |
| `present_course`, `post_course` | Formats output, presents the next-action menu | No |
| `drill_down` | Generates detailed content for one module — loops back to `post_course` | Yes |

State (`agents/state.py`) is a single `AgentState` TypedDict passed through every node and never
mutated in place — each node returns a new state. Every LLM call is cache-first: a SHA256 of the
prompt is the Redis key, with a 24-hour TTL, so the same question from two different sessions
costs tokens exactly once. An async semaphore caps concurrent Groq calls (`max_concurrent` in
`config.yaml`, 50 by default) so a traffic spike queues instead of tripping the provider's rate
limit.

<details>
<summary><strong>Model fallback</strong> — what happens when the primary model is unavailable</summary>

```yaml
llm:
  model: "openai/gpt-oss-120b"
  fallback_models:
    - "openai/gpt-oss-20b"    # smaller, same family — reliably serves
    - "qwen/qwen3.8-27b"      # different family; low TPM allowance here
```

Fallbacks are tried in order on a rate limit, a model outage, or a 5xx — never on auth or a
malformed request, which fail identically everywhere and are raised at once. The order is picked
by what actually serves a request, not by family diversity: `qwen` sits last because its
tokens-per-minute allowance on this account rejects most real prompts outright, so trying it
first would only add a round trip before the model that will answer.

</details>

See [`AGENTFLOW.md`](AGENTFLOW.md) for the full routing logic and conditional edges, and
[`ARCHITECTURE.md`](ARCHITECTURE.md) for the request lifecycle end to end, the async-event-loop
and dependency-injection design notes, and the scaling path from a laptop to a cluster.

## Quick start

```bash
# 1. Redis
brew services start redis            # or: docker compose up redis -d

# 2. Install
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # set GROQ_API_KEY

# 3. Run API + web together
./run-dev.sh                          # API on :8000, web on :3000 — open :3000

# or API alone
./run.sh                              # http://localhost:8000/docs
```

> [!NOTE]
> First run creates `.venv` and installs `frontend/node_modules` automatically.
> `POSTGRES_URL` is optional — without it the API still runs, concepts are just never extracted.

## The web app

`frontend/` is Next.js 14 (App Router), TypeScript, React Three Fiber for the cosmic environment,
and a hand-rolled critically-damped spring physics layer for everything that moves — nothing is a
CSS keyframe. `next.config.mjs` rewrites `/api/*` onto the API, so the browser only ever talks to
one origin and there is no CORS to maintain.

The product is one route with six phases, and the separation between modes is enforced
structurally, not with CSS:

| Phase | Mode | What is mounted |
|---|---|---|
| `discover` | DISCOVER | WebGL: starfield, vortex, particle current, the book |
| `seeding` | DISCOVER | the same, heated — the topic becomes a seed |
| `clarify` | DISCOVER | book withdraws, two questions on top |
| `growing` | DISCOVER | a tree grows while the model writes |
| `explore` | EXPLORE | force-simulated knowledge tree over the starfield |
| `reading` | READ | **the entire WebGL layer is unmounted** |

A long reading session costs nothing in GPU or battery, because there is nothing running behind
it. `lib/treeSim.ts` integrates the tree itself: branches are springs, every node repels every
other, and the repulsion padding is sized for the *label* each node carries rather than its dot —
which is what keeps captions from colliding. Dragging a node pins it and lets the springs
propagate.

<details>
<summary><strong>Content contract</strong> — how model output becomes the tree</summary>

`prompts/templates.py` asks the model for a fixed lesson structure. The recognised headings ("The
core idea", "Think of it this way", "Common mistake", "Key takeaway", …) become the reader's
callout treatments, and the `## Go deeper` list becomes the branches that **Explore deeper** grafts
onto the tree — that section is parsed out and never rendered as prose. Every matcher in
`lib/parse.ts` is tolerant of drift (markdown emphasis, heading hashes, non-breaking hyphens), and
no model output is ever turned into HTML: inline formatting is tokenised and rendered as real
elements. `prefers-reduced-motion` collapses the springs, drops the particle count, and disables
post-processing.

</details>

See [`frontend/README.md`](frontend/README.md) for the full layout and physics notes.

## The Response NLP Service

`response-nlp-service/` extracts explorable concepts from every generation — root, child,
grandchild, every branch — and persists them as a canonical, cross-session vocabulary. Nothing
needs to call an endpoint for the normal flow: a transactional outbox fires on every generation.

```
generation persisted ──► response.created emitted (same transaction) ──► NLP Service consumes it
   ──► candidate extraction (nouns, noun phrases, entities, terminology) ──► filtering
   ──► LLM semantic validation (classifies; never discovers) ──► canonicalization
   ──► concepts + generation_concepts persisted
```

It works on a fresh clone with **no API key** — the default provider is a deterministic mock —
and runs as its own FastAPI service with its own Postgres (ports 5433/6380 in Docker, to avoid
colliding with local instances). See [`response-nlp-service/README.md`](response-nlp-service/README.md)
for the quick start and demo scripts.

## Database

Four SQL files, applied in order. **001 and 002 are the system**; 003 and 004 are additive
migrations you apply when the product earns them, not on day one.

| File | Phase | Adds | |
|---|---|---|---|
| `001_schema.sql` | 1 | The relational exploration system | required |
| `002_example.sql` | 1 | A worked fixture + access patterns | optional |
| `003_vectors.sql` | 2 | pgvector, embeddings | deferred |
| `004_relationships.sql` | 3 | The concept graph | deferred |
| `005_auth.sql` → `007_session_state.sql` | — | Users, Google auth, session state | required for auth |

Phase 1 needs **PostgreSQL 15+ and `pg_trgm`** — no pgvector, no build step. The exploration tree
is `generations.parent_generation_id`; every access pattern the product needs (descend the tree,
walk to the root, list children, find every generation mentioning a concept, rank concepts across
sessions) is a recursive CTE or a plain join, and `002_example.sql` runs all of them against a
fixture so the claim is demonstrated rather than asserted. Three invariants are enforced in the
database itself, not the application: generations are append-only, `depth` is derived by trigger
from the parent, and the tree's integrity is a constraint, not a convention.

```bash
createdb thinktree
psql -d thinktree -v ON_ERROR_STOP=1 -f db/001_schema.sql
psql -d thinktree -v ON_ERROR_STOP=1 -f db/002_example.sql   # optional fixture
```

## API

The six-endpoint flow in `CLAUDE.md`, plus the terminology, explanation, and voice endpoints added
since:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/sessions` | Create a session |
| POST | `/api/v1/sessions/{id}/topic` | Submit a topic, get clarifying questions |
| POST | `/api/v1/sessions/{id}/clarify` | Submit answers + level, get the full course |
| POST | `/api/v1/sessions/{id}/drill-down` | Expand a section, get detailed content |
| GET | `/api/v1/sessions/{id}` | Get session state |
| GET | `/api/v1/terms`, `/api/v1/terms/tree` | Extracted terminology and its tree |
| POST | `/api/v1/terms/explain` | Explain a term in context |
| POST | `/api/v1/selection/explain` | Explain a user-selected passage (`Selector`'s "Explain" action) |
| POST | `/api/v1/sessions/{id}/summarize` | Summarize a session |
| POST | `/api/v1/sessions/{id}/questionnaire` | Submit the clarifying questionnaire |
| POST | `/api/v1/transcribe` | Speech-to-text for a spoken topic (local Whisper, no API key) |
| GET | `/api/v1/health` | Health check |

<details>
<summary><strong>Selection explain and voice input</strong> — two capabilities with their own budgets</summary>

**Explain a selection.** The Selector's "Explain" action has its own prompt and output shape —
no dependency on terminology extraction or the NLP pipeline. A selection is capped at 4,000
characters and its surrounding context at 2,000 (a hint for resolving pronouns, not the thing
being explained), and the same passage explained twice is cached: readers re-select the sentence
they didn't understand.

**Voice input.** The backend sends recorded audio to Groq's `whisper-large-v3` API and returns
the transcription to the existing topic field; users can review it before submitting through the
normal topic workflow. Audio is not persisted by the application. This requires `GROQ_API_KEY`
in the backend environment.

</details>

## Authentication deployment

The frontend and FastAPI backend use the existing PostgreSQL-backed, HttpOnly-cookie session.
Local URLs are `http://localhost:3000` for the frontend and `http://localhost:8000` for the API.

Backend variables are `GROQ_API_KEY`, `ALLOWED_ORIGINS`, `SECURE_COOKIES`,
`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, and
`FRONTEND_URL`. `GROQ_API_KEY` is used for both LLM requests and Whisper
transcription; set it in the backend deployment environment. For local
transcription; set it in the backend deployment environment. For local development use the values
in `.env.example`. The frontend deployment needs `THINK_TREE_API` set to the public FastAPI origin
so its `/api/*` rewrite can preserve the first-party HttpOnly session cookie.

`GOOGLE_REDIRECT_URI` must sit on the **same origin as `FRONTEND_URL`**, not on the backend's own
hostname. The browser only ever talks to the frontend origin through the rewrite, so that is where
the OAuth state cookie and the session cookie are stored; a callback delivered anywhere else
arrives without them and the sign-in fails the state check every time. Leave the variable unset
and it is derived from `FRONTEND_URL`; set it to a foreign origin and the API refuses to start the
flow rather than fail silently. Register the same URI under *Authorised redirect URIs* for the
OAuth client in the Google Cloud console — the value there, in `GOOGLE_REDIRECT_URI`, and in the
token exchange must match byte for byte.

Apply `db/006_google_auth.sql` after `db/005_auth.sql` before deploying the API.

## Scaling

```
docker compose up
  Client ──► Nginx (least-connections) ──► api-1 · api-2 · api-3 · api-4 (4 workers each) ──► Redis
  16 event loops total; scale with `docker compose up --scale api-1=N`
```

Each Uvicorn worker is one event loop handling hundreds of concurrent requests without a thread
per request; while one request waits on Groq, the others proceed. See
[`ARCHITECTURE.md`](ARCHITECTURE.md#scaling-strategy) for the full path from a single machine to a
Kubernetes deployment with autoscaling and Redis Cluster.

## Tests

```bash
pytest                                        # root API: agents, sessions, auth, term repair
cd response-nlp-service && pytest             # extraction, persistence, event pipeline, reliability
```

<br>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/footer-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/footer-light.svg">
    <img alt="Think Tree AI: topic, clarify, level, course modules, drill-down" src="assets/footer-dark.svg" width="100%">
  </picture>
</p>

<p align="center"><a href="#top">Back to top</a></p>
