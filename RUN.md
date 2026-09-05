# Running Think Tree

One command brings up the whole stack.

```bash
./up.sh
```

Then open **http://localhost:3000**.

---

## What it starts

| Service | Port | Purpose |
|---|---|---|
| Redis | 6379 | sessions + LLM cache (API), cache (NLP) |
| PostgreSQL | 5432 | durable store for the NLP service |
| Think Tree API | 8000 | the Response Service |
| NLP Service | 8001 | concept extraction + outbox consumer + recovery sweeper |
| Frontend | 3000 | Next.js UI, proxies `/api/*` to :8000 |

Ctrl-C stops everything the script started. Redis and PostgreSQL are left
running, since they are `brew services` and other things may depend on them.

---

## Steps

### 1. One-time: set your Groq key

The Think Tree API needs it to generate responses. The NLP service does **not** —
it defaults to a deterministic mock provider.

```bash
echo 'GROQ_API_KEY=gsk_your_key_here' >> .env
```

Without it the API still starts, and `up.sh` warns you.

### 2. Start everything

```bash
./up.sh
```

First run takes a few minutes: it creates two virtualenvs, installs
dependencies (including the ~13 MB spaCy model), creates the `response_nlp`
database and applies migrations. Later runs skip all of that.

### 3. Check it came up

```bash
./up.sh --status
```

```
  SERVICE          PORT    STATE
  Redis            6379    up
  PostgreSQL       5432    up
  ThinkTree API    8000    up
  NLP Service      8001    up
  Frontend         3000    up
```

---

## Options

```bash
./up.sh              # start everything
./up.sh --status     # show what is running, then exit
./up.sh --logs       # tail all service logs
./up.sh --stop       # stop everything
./up.sh --no-ui      # APIs only, skip the frontend
./up.sh --rebuild    # reinstall deps and re-run migrations first
./up.sh --help
```

Logs are written per service to `.logs/`:

```bash
tail -f .logs/nlp-service.log
tail -f .logs/think-tree-api.log
tail -f .logs/frontend.log
```

---

## Verifying the NLP pipeline

The NLP service processes any generation inserted into its database — no
endpoint call needed. Insert one and watch it get picked up:

```bash
psql -d response_nlp -c "
INSERT INTO generations (session_id, user_query, full_response, model, prompt_version)
VALUES (gen_random_uuid(), 'How does a Transformer work?',
        'Transformers use self-attention to model relationships between tokens.',
        'openai/gpt-oss-120b', 'explain@v3')
RETURNING generation_id;"
```

Wait a second, then:

```bash
psql -d response_nlp -c "
SELECT c.canonical_name, c.concept_type, gc.relevance_score
  FROM generation_concepts gc JOIN concepts c USING (concept_id)
  ORDER BY gc.created_at DESC LIMIT 10;"
```

Or via HTTP, using the id returned above:

```bash
curl localhost:8001/generations/<generation_id>/concepts | python3 -m json.tool
curl localhost:8001/processing/<generation_id>          | python3 -m json.tool
curl localhost:8001/metrics | grep nlp_processing
```

---

## How the two services connect

They are wired. The Think Tree API writes a `generations` row into
`response_nlp` after every generated response — and does nothing else:

```text
POST /clarify     -> course generated   -> INSERT generations (root, depth 0)
POST /drill-down  -> section expanded   -> INSERT generations (child of the last)
                                              |
                          trigger emits response.created (same transaction)
                                              |
                          NLP consumer -> candidates -> LLM -> concepts
```

The API contains **no event code and no HTTP call to the NLP service**. It
writes one row; the database trigger does the rest. That is why adding a
producer was a single INSERT.

Redis still holds the live session (1-hour TTL) — it drives the step-by-step
flow. PostgreSQL holds the durable history and the exploration tree.

**Failures are swallowed on purpose.** If PostgreSQL is unreachable the API
still boots and still serves courses; only the NLP pipeline goes quiet, with a
warning in the log. The user's course was generated successfully, and failing
their request because a downstream history write failed would be the wrong
trade.

Configure with `POSTGRES_URL` (env var wins) or `postgres.url` in `config.yaml`.

### Verify it end to end

```bash
B=http://localhost:8000/api/v1
SID=$(curl -s -X POST $B/sessions | python3 -c "import json,sys;print(json.load(sys.stdin)['session_id'])")
curl -s -X POST $B/sessions/$SID/topic   -H 'Content-Type: application/json' -d '{"topic":"How do neural networks learn?"}' >/dev/null
curl -s -X POST $B/sessions/$SID/clarify -H 'Content-Type: application/json' -d '{"answers":"I know basic algebra.","level":"beginner"}' >/dev/null
curl -s -X POST $B/sessions/$SID/drill-down -H 'Content-Type: application/json' -d '{"section":"Backpropagation"}' >/dev/null
sleep 4

psql -d response_nlp -c "
WITH RECURSIVE t AS (
  SELECT generation_id, parent_generation_id, depth, user_query, ARRAY[generation_id] path
    FROM generations WHERE session_id='$SID' AND parent_generation_id IS NULL
  UNION ALL
  SELECT c.generation_id, c.parent_generation_id, c.depth, c.user_query, t.path||c.generation_id
    FROM generations c JOIN t ON c.parent_generation_id=t.generation_id)
SELECT repeat('   ',t.depth)||left(t.user_query,32) AS node, rp.concept_status,
       (SELECT count(*) FROM generation_concepts gc WHERE gc.generation_id=t.generation_id) AS concepts
  FROM t JOIN response_processing rp USING (generation_id) ORDER BY t.path;"
```

### Sibling branches

`POST /drill-down` accepts an optional `parent_generation_id`. Without it the
parent is the last generation in the session, so repeated drill-downs chain.
Send it explicitly to drill into two sections of the *same* course and get
siblings rather than a chain — the frontend has the id from the tree.

---

## Troubleshooting

**A port is already in use.** `up.sh` detects this and leaves the existing
process alone rather than fighting it. Free the port or stop the other process:

```bash
lsof -nP -iTCP:8001 -sTCP:LISTEN
```

**Migrations failed.** The full output is in `.logs/migrate.log`.

**Concepts are not appearing.** Check the background workers actually started:

```bash
grep -E "outbox consumer|recovery sweeper" .logs/nlp-service.log
```

**Redis or PostgreSQL will not start.**

```bash
brew services list
brew services restart redis
brew services restart postgresql@16
```
