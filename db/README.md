# Database

Five files, applied in order. **001 and 002 are the system.** 003 and 004 are
additive migrations you apply when the product earns them — not on day one.

```
001_schema.sql          PHASE 1   relational exploration system   ← required
002_example.sql         PHASE 1   worked fixture + access patterns
003_vectors.sql         PHASE 2   pgvector, embeddings            ← deferred
004_relationships.sql   PHASE 3   concept graph                   ← deferred
007_learning_memory.sql  PHASE 4   authenticated learning memory
```

```bash
createdb thinktree
psql -d thinktree -v ON_ERROR_STOP=1 -f db/001_schema.sql
psql -d thinktree -v ON_ERROR_STOP=1 -f db/002_example.sql   # optional fixture
```

Phase 1 needs **PostgreSQL 15+ and `pg_trgm`** — no pgvector, no build step.
15+ specifically for `UNIQUE NULLS NOT DISTINCT` (used in 004) and generated
columns; 004 documents the 14-and-earlier fallback.

## Phase 1 — what you get

```
sessions ──< generations ──< generation_concepts >── concepts
                 │  └─ parent_generation_id (self, the tree)
                 ├──< summaries
                 └──1 generation_annotations
```

Six tables. The exploration tree is `generations.parent_generation_id`, and
every access pattern the product needs is a recursive CTE or a plain join —
descend the tree, walk to the root, list children, find every generation
mentioning a concept, rank concepts across sessions. `002_example.sql` runs all
seven of them against a fixture, so the claim is demonstrated rather than
asserted.

Three invariants are enforced in the database, not the application: generations
are append-only (UPDATE raises), `depth` is derived by trigger from the parent,
and a generation cannot parent across sessions.

## Phase 2 — `003_vectors.sql`

Adds the `vector` extension, `embedding` / `embedding_model` / `embedded_at` on
`concepts`, and an HNSW index.

**Apply it when** concept dedup starts visibly failing on synonyms. Phase 1
dedups on exact `name_key` plus trigram similarity, which catches casing,
spacing and typos but not *"self-attention"* vs *"intra-attention"* — same idea,
almost no shared trigrams, two rows. When your `concepts` table has visible
synonym clusters, or the UI needs "related concepts" that name matching cannot
find, that is the signal.

**Set `:embedding_dim` at the top of the file to match your chosen model.** It
is the one value here that is expensive to change later — a wrong width is a
table rewrite and an index rebuild, not an `ALTER TYPE`. That is the whole
reason the column is not in `001`: the dimension is unknowable until the model
is chosen, and nothing in this repo currently produces embeddings at all.

> The configured LLM (`openai/gpt-oss-120b` on Groq, per `config.yaml`) is a
> chat model. Phase 2 needs a separate embedding provider, which is a new
> dependency and a new key — part of the cost of this phase.

## Phase 3 — `004_relationships.sql`

Adds `concept_relationships`: directed, typed, evidence-bearing edges between
concepts, one row per *assertion* so provenance survives.

**Apply it when** you have a product question about the structure of the
knowledge rather than one user's path through it — *"what should I learn
first"*, *"what does this depend on"*, *"show me the map"*. If every question
you have is answered by walking the generation tree, these edges are cost with
no benefit: they need an extractor, a controlled vocabulary, and a curation
story that the tree does not.

It is a graph *in PostgreSQL*, not a graph database. A recursive CTE over an
indexed edge table handles 2–4 hop traversal comfortably and keeps edges in the
same transaction and backup as the generations that evidence them. A dedicated
graph store is justified by variable-length traversal over many hops, shortest
path, or structural pattern matching — reach for it when a query demands it, not
an architecture diagram.

Note the asymmetry with Phase 1: concept edges are user-supplied and **can form
cycles**, so every traversal needs an explicit cycle guard. The generation tree
never does — immutability plus strictly increasing `depth` makes cycles
structurally impossible there.

## Ordering and independence

003 and 004 are independent. Either, both, or neither, in any order. Neither
rewrites anything in 001, and Phase 3 does not need embeddings to work.

The numbering leaves room: further Phase 1 migrations go in as `005+` regardless
of whether 003 and 004 have been applied. If this ever outgrows plain `psql`,
the files are already shaped like Alembic revisions.

## Phase 4 — `007_learning_memory.sql`

Adds nullable `sessions.owner_id` plus `learning_events` and `user_concepts`.
It depends on `005_auth.sql` for users and `001_schema.sql` for sessions and
concepts. Apply it after those migrations:

```bash
psql "$POSTGRES_URL" -v ON_ERROR_STOP=1 -f db/007_learning_memory.sql
```

Redis still owns active workflow state. PostgreSQL owns authenticated learning
history and concept progress, so clearing Redis does not erase the learner's
history. The initial mastery model is deterministic and deliberately does not
use embeddings, vectors, or semantic retrieval.
