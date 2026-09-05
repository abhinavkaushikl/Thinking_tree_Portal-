# Response NLP Service

Extracts explorable concepts from generated LLM responses and persists them as a
canonical, cross-session vocabulary.

**Every generation automatically triggers processing** — root, child,
grandchild, every branch — via a transactional outbox. Nothing needs to call an
endpoint for the normal flow.

```text
User query
  -> Response Service generates a response
  -> generation persisted            (generations)
  -> response.created emitted        (outbox_events, same transaction)
  -> NLP Service consumes the event
  -> loads the response from PostgreSQL
  -> candidate extraction            (nouns, noun phrases, entities, terminology)
  -> candidate filtering
  -> LLM semantic validation         (classifies; never discovers)
  -> canonicalization
  -> concepts + generation_concepts persisted
  -> processing = completed
```

## Quick start

Works on a fresh clone with **no API key** — the default provider is a
deterministic mock.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # includes the spaCy model wheel
cp .env.example .env                     # set DATABASE_URL for your machine
createdb response_nlp
alembic upgrade head
uvicorn app.main:app --reload --port 8001
```

```bash
docker compose up --build                # postgres + redis + migrate + api
```

Compose publishes Postgres on **5433** and Redis on **6380** to avoid colliding
with local instances.

- Docs http://localhost:8001/docs · Metrics `/metrics` · Health `/health`

### Demos

```bash
python scripts/demo_extraction.py     # response -> NLP candidates
python scripts/demo_validation.py     # + LLM validation
python scripts/demo_persistence.py    # + PostgreSQL persistence
```

## Architecture

```text
app/
├── api/          routes, dependency wiring
├── core/         config, logging, metrics, retry
├── db/           engine, session, models/
├── schemas/      pydantic contracts
├── repositories/ query construction (never commits)
├── nlp/          deterministic candidate extraction (spaCy)
├── llm/          semantic validation (mock / OpenAI-compatible)
├── services/     canonicalization, persistence, processing, recovery
├── events/       outbox consumer + handlers
├── cache/        Redis (accelerator only)
└── main.py
```

Three background loops run in-process by default: the **outbox consumer**, the
**recovery sweeper**, and nothing else. Both can be disabled on the API and run
as separate workers — the outbox is safe for many consumers.

## Environment variables

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://…/response_nlp` | **Own database — see warning below** |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 10 / 5 | `pool_pre_ping` is always on |
| `REDIS_URL` | `redis://localhost:6379/0` | cache only; service runs without it |
| `LLM_PROVIDER` | `mock` | `mock` \| `openai` |
| `LLM_API_KEY` | — | required only for `openai` |
| `LLM_BASE_URL` | OpenAI | Groq: `https://api.groq.com/openai/v1` |
| `LLM_MODEL` | `gpt-4o-mini` | |
| `LLM_TIMEOUT_SECONDS` | 30 | |
| `LLM_ALLOW_EXPANSION` | `false` | lets the validator add unlisted terms |
| `EVENTS_CONSUMER_ENABLED` | `true` | false ⇒ run consumers as workers |
| `EVENTS_POLL_INTERVAL_SECONDS` | 1.0 | |
| `RECOVERY_ENABLED` | `true` | reclaims expired leases |
| `RETRY_MAX_ATTEMPTS` | 3 | transient failures only |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `json` | |

All configuration flows through `app/core/config.py`. No module reads
`os.environ` directly, and `.env` is gitignored and untracked.

> **⚠️ This service owns its own database.** Do not point `DATABASE_URL` at the
> Think Tree `thinktree` database. Both define `generations`, `concepts` and
> `generation_concepts` with different columns for the same names
> (`full_response` vs `response_text`, `canonical_name` vs `name`,
> `start_position`/`end_position` vs a `spans` JSONB array). The migration would
> fail on the existing tables, and forcing it through would corrupt them.

## API endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | liveness — touches nothing |
| `GET` | `/health/ready` | readiness — pings the DB; reports Redis without gating on it |
| `GET` | `/metrics` | Prometheus exposition |
| `POST` | `/process/{generation_id}` | **manual/recovery only** — `?force=true` reprocesses |
| `GET` | `/processing/{generation_id}` | processing status |
| `GET` | `/generations/{generation_id}/concepts` | extracted concepts |
| `GET` | `/events/{generation_id}` | outbox emission + delivery state |

**The frontend never calls `POST /process`.** Clicking a concept creates a
generation; the trigger emits the event; NLP processes it. That endpoint exists
for manual recovery, debugging, reprocessing and administration.

## Event contract

```json
{
  "event_type": "response.created",
  "event_id": "uuid",
  "generation_id": "uuid",
  "session_id": "uuid",
  "parent_generation_id": "uuid | null"
}
```

Identifiers only — never the response text. The consumer loads the body from
PostgreSQL, so the event stays small, cannot go stale, and is not a second
source of truth. `parent_generation_id` is carried for other consumers; this
service never reads it.

## Database schema

```text
generations ──< generation_concepts >── concepts
     │  └─ parent_generation_id (self — the tree)
     ├──1 response_processing
     └──< outbox_events (by aggregate_id)
```

| Table | Key | Notes |
|---|---|---|
| `generations` | `generation_id` | `session_id`, self-FK, derived `depth` |
| `concepts` | `concept_id` | unique on `lower(btrim(canonical_name))`; **global, not session-scoped** |
| `generation_concepts` | `(generation_id, concept_id)` | scores, spans, extraction provenance |
| `response_processing` | `generation_id` | status, `attempt_count`, `lease_expires_at` |
| `outbox_events` | `event_id` | status, backoff, `available_at` |

Two triggers on `generations`, both `FOR EACH ROW`:

- `generations_emit_created_event` (AFTER INSERT) — writes the outbox row in the
  inserting transaction.
- `generations_enforce_tree` (BEFORE INSERT) — rejects cross-session parenting
  and derives `depth`.

Every FK is indexed, so cascades never sequential-scan.

## Migrations

```bash
alembic upgrade head
alembic revision --autogenerate -m "add x"
alembic downgrade -1
alembic current
```

Read every autogenerated migration before committing: autogenerate sees tables
and columns, not data, and cannot know a rename is a rename rather than a drop
plus an add. Constraint naming conventions are set before any model is defined,
so `downgrade` can drop what `upgrade` created — the roundtrip is tested.

## Testing

```bash
pytest                         # full suite
pytest -m "not integration"    # no database required
pytest tests/test_final_integration.py -v
```

Integration tests **skip** rather than fail when PostgreSQL is unreachable, run
inside a rolled-back transaction, and namespace their concept names — so the
suite passes repeatedly, in any order, before or after the demos commit data.

## Docker commands

```bash
docker compose up --build          # postgres + redis + migrate + api
docker compose logs -f api
docker compose exec api alembic current
docker compose down -v             # -v also drops volumes
```

Migrations run as a **one-shot `migrate` service**, not in the api entrypoint:
with several api replicas, an entrypoint migration means N processes racing to
apply the same DDL. `api` waits on `service_completed_successfully`.

## Batch 2 — NLP candidate extraction

Deterministic concept-candidate extraction with spaCy. No LLM, no network, no
randomness: the same text always yields the same candidates.

```text
response text
     |
  spaCy parse                  (once, shared)
     |
 +---+-------+--------+-------------+
 |           |        |             |
noun    noun_phrase  entity    terminology     4 independent extractors
 |           |        |             |
 +---+-------+--------+-------------+
     |
 normalize  ->  filter  ->  dedupe
     |
candidate terms
```

```bash
python scripts/demo_extraction.py           # worked examples
python scripts/demo_extraction.py "your text here"
pytest tests/test_nlp_pipeline.py -v
```

```python
from app.nlp import extract_candidates

result = extract_candidates("Transformers use self-attention.")
for c in result.candidates:
    print(c.term, c.source, c.start_position, c.end_position)
```

### Design decisions

**This layer only proposes.** It is a candidate generator; explorability is
decided later. That asymmetry sets every threshold: a false positive costs one
row a later stage discards, a false negative is invisible and permanent. So the
filters reject only what is obviously not a concept, and component nouns are
kept alongside the phrases that contain them.

**Two normalization functions, not one.** `normalization_key()` is lossy and
used only to answer "same concept?" — it collapses case, separators and
plurality. `normalize()` produces the readable stored form. One string cannot
both match well and read well; splitting them is what lets "self attention" and
"self-attention" collapse while storing a single "Self-Attention".

**Merging is deliberately conservative.** Only morphological variants merge.
Near-synonyms ("self-attention" vs "intra-attention") stay separate candidates —
a wrong merge here is silent and unrecoverable, and judging synonymy is the
LLM's job in a later batch.

**All-caps is disambiguated by shape, not a word list.** A multi-token all-caps
term, or a single token longer than six characters, is shouting and gets
title-cased ("SELF-ATTENTION" -> "Self-Attention"). Shorter single tokens are
treated as acronyms and preserved ("RLHF", "QKV").

**The VBN pattern is load-bearing.** spaCy tags attributive past participles as
VERB/VBN, not ADJ, so "distributed computing", "supervised learning" and
"pretrained model" are invisible to any adjective-based pattern. One rule
recovers a large slice of ML vocabulary.

**Pattern repetition is bounded, not `OP:"+"`.** The small model mistags freely
on technical prose; an unbounded noun run swallows the mistag and produces a
five-word term from a three-word concept. Explicit optional slots cap the damage
from one bad tag at one token.

**Hyphen fragments are dropped.** spaCy tokenises "self-attention" as
["self", "-", "attention"], so a naive noun pass emits "Self" and "Attention".
The compound is already captured whole elsewhere.

**Positions point at the surface form, not the term.** The text may read
"Transformers" where the canonical term is "Transformer", so
`text[start:end] != term` by design — highlighting needs the surface span,
storage needs the canonical name. A test asserts the surface always normalizes
back to its own term, which is what proves offsets were not shifted.

**One parse, four extractors.** Re-parsing per extractor would cost 4x CPU for
identical output — the obvious trap in a fan-out design.

### Known limitation

`en_core_web_sm` mis-parses short verb-final technical sentences. In
"A convolutional neural network works." it tags "works" as NOUN and chunks the
whole clause as one noun phrase, so the term absorbs it. No POS or dependency
signal separates them. Left as over-generation rather than special-cased;
`test_known_limitation_verb_final_sentences` documents it and will fail if a
larger model fixes it.

## Batch 3 — LLM semantic validation

The NLP layer proposes; this layer judges. It is a **classifier over a fixed
candidate list**, not a second extractor.

```text
Response -> NLP -> Candidates -> LLM -> Validated Concepts
```

```bash
python scripts/demo_validation.py          # mock provider, no API key
LLM_PROVIDER=openai LLM_API_KEY=sk-... python scripts/demo_validation.py
pytest tests/test_llm_validation.py -v
```

```python
from app.llm import get_provider
from app.nlp import extract_candidates

candidates = extract_candidates(text).terms
result = await get_provider().validate_concepts(text, candidates)
for c in result.above(0.7):
    print(c.canonical_name, c.concept_type, c.confidence)
```

### Design decisions

**Hallucinations are dropped, by default.** A concept the model returns that was
never in the candidate list is discarded. Letting it through would silently
reintroduce the ungrounded extraction the NLP stage exists to prevent, and the
invented term would be indistinguishable from a real one downstream.
`LLM_ALLOW_EXPANSION=true` is the documented switch for when discovery becomes a
deliberate feature.

**Matching is by normalization key, not string equality.** A model answering
"Self-Attention" for the candidate "self attention" is correct; strict
comparison would throw it away as a hallucination. Batch 2's key function is
reused so the two layers cannot disagree about identity.

**Omissions are carried through, not dropped.** A candidate the model never
mentions comes back as `explorable=False` with a reason. Otherwise "rejected"
and "never judged" are indistinguishable. The result is total over the input:
every candidate in, every candidate out.

**Reconciliation lives in `base.py`, not in a provider.** Every provider —
including the mock — is held to the same integrity rules, so the mock cannot
accidentally pass a weaker contract than production.

**Structured output only; no regex anywhere.** A strict JSON schema with
`additionalProperties: false` and a complete `required` list. If the payload is
not valid JSON matching that schema, it is an error to surface, not a string to
salvage. The schema's enum is generated from `ConceptType`, so the two cannot
drift — a test asserts it.

**Errors are typed by what the caller should do.** `LLMTimeoutError` and
`LLMProviderError` are retried with exponential backoff; `LLMResponseError` is
not, because a schema violation is deterministic and retrying only burns quota.
A test asserts malformed output causes exactly one call.

**NaN confidence is rejected explicitly.** It passes `ge=0.0, le=1.0` silently —
every comparison against NaN is False — and would then sail through any
downstream threshold.

**An unknown `concept_type` degrades to `other`; a bad confidence does not.**
One odd label should not lose fifty good concepts, but a corrupt confidence
poisons every threshold that reads it.

**A compound inherits its head noun's emptiness.** "Useful Information" is no
more explorable than "information" — qualifying a generic noun does not create a
concept. Found by running the demo, not by reading the code.

**The mock needs no key and no network.** It applies a small deterministic rule
set mirroring the prompt's decision boundary, so the whole pipeline is runnable
on a fresh clone and every downstream test has a stable fixture. It is not
trying to be a language model.

**`OpenAIProvider` speaks to anything OpenAI-compatible** via `LLM_BASE_URL` —
OpenAI, Groq, Together, vLLM, Ollama. The parent Think Tree service runs on
Groq, so one class covers both.

## Batch 4 — Concept persistence and canonicalization

```text
validated concepts -> concepts (canonical, shared) -> generation_concepts
```

```bash
python scripts/demo_persistence.py     # writes G001 and commits
psql -d response_nlp -c "SELECT c.canonical_name, gc.relevance_score \
  FROM generation_concepts gc JOIN concepts c USING (concept_id) \
  WHERE gc.generation_id = '01950002-0000-7000-8000-000000000001';"
```

`extraction_method = spacy+noun_phrase+ner+terminology+llm_validation`,
`extraction_version = v1`.

### Design decisions

**Concept identity is the database's expression index, not a stored column.**
The unique index is on `lower(btrim(canonical_name))`, so there is no second
value that can drift out of sync with the name.
`CanonicalizationService.dedup_key` recomputes that expression in Python only to
*predict* what the index will do — and a test round-trips both through
PostgreSQL to prove they agree.

**`get_or_create_concept` is one statement, not SELECT-then-INSERT.** Between a
SELECT and an INSERT another worker can insert the same name, and the loser gets
a UniqueViolation that has already poisoned the surrounding transaction. The
upsert pushes the race into the database, where the unique index resolves it
atomically. `ON CONFLICT DO UPDATE` rather than `DO NOTHING` because `DO NOTHING`
returns no row on conflict, forcing a second round-trip to fetch the winner.

**`xmax = 0` distinguishes insert from update.** `RETURNING` looks identical
either way, so there is no other way to know whether the call created the row.
Verified against PostgreSQL rather than assumed.

**Batch upserts deduplicate first.** A multi-row `INSERT ... ON CONFLICT` that
hits the same key twice raises *"ON CONFLICT DO UPDATE command cannot affect row
a second time"* — which is exactly what a response mentioning both "Transformer"
and "transformers" produces.

**Descriptions are enriched, never clobbered.** An existing NULL is filled from
the incoming value; a description already present survives.

**Idempotency comes from natural keys, not from checking first.** The composite
PK `(generation_id, concept_id)` makes a duplicate link impossible, and the link
upsert turns re-processing into a refresh of scores and spans rather than an
IntegrityError or a second row.

**The service never commits.** The transaction boundary belongs to the caller,
which is what makes persisting twelve concepts atomic: the generation is either
fully processed or untouched, never half-linked.

**Lazy exports in `app/services/__init__.py`.** `repositories.concept` depends on
`services.canonicalization_service` — legitimate, since canonicalization is pure
domain logic with no I/O. But importing any module under `app.services` runs the
package `__init__` first, which would eagerly import the persistence service,
which imports the repositories mid-initialization. PEP 562 `__getattr__` resolves
the names on first access instead.

### Two bugs the tests caught

**Reserved `LogRecord` keys.** `extra={"created": ...}` and `extra={"name": ...}`
raise `KeyError` inside `logging.Logger.makeRecord` — it does not warn or drop.
Both would have crashed at runtime in the exact code path being observed.
`tests/test_logging_safety.py` now AST-scans every literal `extra={...}` in
`app/` and fails the build on a collision; `core.logging.safe_extra()` prefixes
colliding keys rather than dropping their values.

**Tests that assumed an empty `concepts` table.** `concepts` is canonical
vocabulary shared across every generation, so it is never empty in a real
database — asserting `created is True` against a literal "Transformer" depended
on global emptiness. Each test now namespaces its concept names, so the suite
passes repeatedly and in any order, before or after the demo commits.

## Batch 5 — End-to-end processing pipeline

```text
generation_id -> load -> NLP -> filter -> LLM -> canonicalize
              -> concepts -> generation_concepts -> completed
```

```bash
curl -X POST localhost:8001/process/{generation_id}
curl        localhost:8001/processing/{generation_id}
curl        localhost:8001/generations/{generation_id}/concepts
```

`POST /process/{id}?force=true` reprocesses a completed generation.

**These are manual / recovery endpoints.** Nothing calls them automatically;
the event mechanism arrives in Batch 6. That is why it is safe for them to be
synchronous.

### Design decisions

**This service owns its transactions — three of them.** Every other service
here takes a session and never commits. This one takes the session *factory*,
because the failure path needs a transaction of its own:

1. **claim** — status=processing, attempt_count+1, committed alone so other
   workers see the claim immediately.
2. **work** — concepts + links + status=completed, in one transaction, so a
   generation is never left half-linked.
3. **failure** — status=failed + last_error, in a **new** transaction.

Step 3 is the whole reason for the design. Writing the failure inside the work
transaction means the rollback that discards the failed work also discards the
record that it failed — leaving the row stuck in `processing` forever with no
explanation.

**The claim is a guarded upsert, not SELECT-then-UPDATE.** Two workers running
`SELECT status` both see 'pending', both proceed, and both process the same
generation — duplicating LLM spend. `ON CONFLICT DO UPDATE ... WHERE status IN
('pending','failed')` makes the transition itself the lock: exactly one
statement can move a row out of pending, and the loser gets no row back.

**`attempt_count` increments on claim, not on completion,** so a run that dies
without reporting back still leaves evidence it was tried.

**The LLM call happens outside every transaction.** A network call that can take
thirty seconds must not hold a database transaction open — that is how pools are
exhausted and idle-in-transaction locks accumulate.

**`outcome` is separate from `status`.** `completed` and `already_completed`
both leave status=completed, but only one did work; a caller retrying a batch
needs to tell them apart.

**`POST /process` returns the terminal status, not `"processing"`.** Batch 5
processes synchronously, so the work is already done when the response is
written — reporting "processing" would make the field useless for deciding
whether to poll. When Batch 6 makes this asynchronous, "processing" becomes the
honest answer.

**409 for a locked generation, not 202.** Another worker holds the claim; the
caller should retry rather than assume this call scheduled anything.

**Empty concepts is 200, not 404.** A generation with no concepts is a valid
outcome; `status: null` distinguishes "not processed yet" from "processed,
found nothing".

## Batch 6 — Automatic NLP trigger for every generation

```text
NEW generation_id -> response.created -> NLP processing
```

Every generation, at every depth, in every branch, automatically. The frontend
never calls `POST /process`.

### The invariant is enforced by a database trigger

`generations AFTER INSERT` writes the `outbox_events` row, in the inserting
transaction.

This is the central decision of the batch. `generations` is written by the
**Response Service — a different codebase this service does not control.** Any
application-level "remember to emit an event" is a convention across a service
boundary, and conventions get missed: by a new endpoint, a backfill, a data
migration, or someone's `psql` INSERT.

A trigger fires per row, inside the writing transaction. It cannot be forgotten
or bypassed, and it has no notion of root versus child — it sees one NEW row and
emits one event. The acceptance criterion ("no special handling for the root")
becomes a structural property rather than a code path someone has to keep
getting right.

Verified by inserting a root, child and grandchild through **raw SQL**, with no
application code in the path, and confirming all three emit.

### Transactional outbox

The event and the generation share a transaction: if the generation commits the
event exists, and if it rolls back so does the event. There is no window where a
generation exists without its event — the failure "publish after commit" cannot
avoid, because the process can die between the two. A test asserts a rolled-back
generation leaves no event.

Delivery is separate and retryable: `pending -> publishing -> published`, with
`failed` re-armed under doubling backoff, capped at 5 attempts.

### Event payload carries no response text

```json
{"event_type":"response.created","event_id":"...","generation_id":"...",
 "session_id":"...","parent_generation_id":"..."}
```

The consumer loads the body from PostgreSQL, so the event stays small, cannot go
stale relative to the row, and never becomes a second source of truth. A test
asserts the payload has exactly these five keys and does not contain the
response.

`parent_generation_id` is carried for consumers that care about lineage. **This
service never reads it.**

### The critical rule, tested rather than asserted

`ResponseCreatedHandler` reads `generation_id` and nothing else that affects
behaviour. `test_handler_never_reads_parent_generation_id` parses the handler
with AST, strips docstrings (they legitimately discuss parentage), and fails if
the executable source mentions `parent_generation_id`, `depth` or `is_root`. A
companion test proves that guard actually catches a violation, so it cannot pass
vacuously.

### Other decisions

**`FOR UPDATE SKIP LOCKED` on claims.** Several consumer processes are safe:
each skips rows another already holds instead of blocking. Without it two
consumers either serialise or both deliver the same event.

**The claim commits before any handler runs.** Holding the claim transaction
across handler execution would keep a database transaction open for the length
of an LLM call, and would deadlock against the handler's own sessions.

**Unroutable events are marked published, not failed.** This consumer is simply
not interested in them; leaving them pending would retry forever.

**`NOT_FOUND` does not retry.** The generation was deleted between the event
being written and delivered — an ordinary race, and retrying would fail
identically forever. `FAILED` does retry.

**Stale claims are recoverable.** `reclaim_stale()` returns events stuck in
`publishing` (a consumer killed mid-delivery) to the queue — otherwise nothing
would ever pick them up, the one way this design could silently drop work.

**Polling, not LISTEN/NOTIFY.** NOTIFY is fire-and-forget and is lost when no
session is listening, so it can accelerate a poll loop but cannot replace it
without reintroducing dropped events. The outbox row is the durable signal.

### Running consumers separately

The consumer runs in-process by default. To scale it out, set
`EVENTS_CONSUMER_ENABLED=false` on the API and run the same loop as separate
workers — the outbox is already safe for many consumers.

`GET /events/{generation_id}` shows emission and delivery state for operational
visibility.

## session_id integrity

`session_id` is the unit a user experiences — one exploration journey. Two
invariants hold it together, both enforced by the `generations_enforce_tree`
BEFORE INSERT trigger, because neither can be expressed as a column CHECK
(both depend on another row):

**A generation belongs to its parent's session.** Without this, a child can
claim a different session than its parent and silently split one tree across
two. The recursive CTEs that walk a tree by `session_id` then return a partial
tree, with no error anywhere — the worst kind of bug, because the query
succeeds.

**`depth` is derived, never trusted.** A client-supplied depth is a
denormalised copy of something the tree already knows, and any value it sends
can disagree with reality. The trigger sets `parent.depth + 1`. Roots are left
alone so `ck_generations_root_iff_depth_zero` still rejects a root claiming a
non-zero depth.

**Do not pass `depth` when inserting.** The trigger derives it and
`eager_defaults` on the mapper returns it, so `child.depth` is correct
immediately. If you *do* pass it, the database still corrects the row, but
SQLAlchemy keeps the value you sent in memory until you refresh — it does not
fetch back columns the ORM set itself.

### Where session_id lives, and where it deliberately does not

| Table | session_id | Why |
|---|---|---|
| `generations` | **yes** | the source of truth |
| `outbox_events` | in payload | `response.created` carries it for consumers |
| `response_processing` | no | reachable via `generations` in one join |
| `generation_concepts` | no | same; a copy could disagree with the original |
| `concepts` | **never** | canonical vocabulary is global by design |

`concepts` being session-free is the point of Batch 4: two sessions mentioning
"Transformer" resolve to one row. Scoping concepts per session would defeat the
canonical vocabulary entirely. A test asserts it.

Session-scoped queries join through `generations`:

```sql
SELECT c.canonical_name, count(*) AS mentions
  FROM generation_concepts gc
  JOIN generations g USING (generation_id)
  JOIN concepts    c USING (concept_id)
 WHERE g.session_id = :session_id
 GROUP BY c.canonical_name ORDER BY mentions DESC;
```

## Batch 7 — Production reliability and observability

```bash
curl localhost:8001/metrics          # Prometheus exposition
curl localhost:8001/health/ready     # reports redis, but does not gate on it
```

### Idempotency

Three identical `response.created(G001)` events produce one processing record
and one set of concepts. The guarantee is in the schema, not in a code path:
`response_processing` is keyed by `generation_id`, `generation_concepts` by
`(generation_id, concept_id)`, and every write is an upsert. The claim is a
guarded transition, so two workers racing on one generation yield exactly one
winner — tested with `asyncio.gather`.

### Retries — classification first, backoff second

The value is in *what* gets retried. Retrying a permanent failure is worse than
not retrying: it multiplies cost, delays the error reaching a human, and on a
rate limit makes the outage deeper.

| Transient (retried) | Permanent (raised immediately) |
|---|---|
| `LLMTimeoutError` | `LLMResponseError` — same prompt, same schema violation |
| `LLMProviderError` (5xx, 429) | `IntegrityError` — data, not timing |
| `OperationalError`, `InterfaceError` | `ProgrammingError`, `ValueError`, `TypeError` |

Permanent is checked **first**, because `IntegrityError` and `OperationalError`
both subclass `DBAPIError` — without ordering, a constraint violation would
retry forever. Backoff is exponential and capped, with **full jitter**: without
it, N workers that failed on one downstream outage all retry at the same instant
and recreate the herd that caused it. Rate limits get their own longer policy,
detected by message substring because providers surface 429s through a dozen
exception types.

### Redis — accelerator only

Every method swallows its own errors and behaves as a miss. A cache that can
raise turns a performance dependency into an availability one.

Verified by **stopping Redis and running the full pipeline**: the generation
processed, 5 concepts persisted, `/health/ready` reported `redis: false` and
`status: ready`. Redis is deliberately excluded from the readiness verdict — it
is reported so degradation is visible, not so it can pull every replica out of
the load balancer.

Socket timeout is 250 ms: an unresponsive Redis must fail fast into a miss
rather than adding its timeout to every request. The cache is invalidated on the
**write** path, not left to TTL, so a reprocess can never be masked by a stale
entry. Only settled (`completed`) results are cached — caching mid-processing
would pin an incomplete concept list.

### Structured logging

Every processing operation logs all nine required fields as JSON:

```json
{"event_id":"...","generation_id":"...","session_id":"...","candidate_count":4,
 "validated_concept_count":4,"llm_latency":0.08,"processing_latency":27.08,
 "attempt_count":1,"status":"completed"}
```

`event_id` and `session_id` are threaded through the handler for observability
**only** — neither influences what is processed, which is why the handler still
cannot branch on lineage. A test asserts no field collides with a reserved
`LogRecord` attribute, since that raises `KeyError` inside logging itself.

### Metrics

`/metrics` in Prometheus text format. Hand-rolled rather than `prometheus_client`
because that library's multiprocess mode needs a shared directory and careful
gunicorn wiring, and getting it subtly wrong yields metrics that look fine and
are wrong. Counters render as `0` when never incremented — absent series break
alerting expressions in ways that zero does not.

All eight required metrics, plus cache, event and recovery counters.

### Recovery — an expiring lease

A worker killed mid-run would otherwise leave `concept_status='processing'`
forever: the claim guard only admits `pending`/`failed`, so nothing would ever
touch it again and the generation is silently lost.

`response_processing.lease_expires_at` fixes this two ways. The claim guard also
admits rows whose lease has expired, so recovery is not the only path out; and a
sweeper reclaims them on an interval, sweeping once at startup — the likeliest
reason this process is starting is that the previous one died.

Reclaimed rows go to `failed`, not `pending`: the attempt did happen and did not
finish, and `last_error` records why. Resetting silently to pending would erase
the evidence that a worker keeps dying there.

The lease is 300s — comfortably longer than a slow LLM call, because stealing a
live worker's row is worse than delayed recovery.

## Batch 1 scope

Implemented: SQLAlchemy models · async engine · Alembic + initial migration ·
Pydantic settings · env vars · FastAPI app · `/health` · session dependency ·
repositories · structured logging · Dockerfile · Compose · pytest.

Deliberately absent: concept extraction · LLM calls · events · Redis caching.
`app/nlp`, `app/llm`, `app/services`, `app/events` and `app/cache` are empty
packages marking where those land.
