-- =============================================================================
--  Think Tree — semantic layer
--
--  PHASE 2 — pgvector · embeddings · similarity search
--  Requires: db/001_schema.sql, pgvector 0.5+
--
--  Apply with:
--      psql -d your_database -v ON_ERROR_STOP=1 -f db/003_vectors.sql
--
--  ---------------------------------------------------------------------------
--  APPLY THIS WHEN, AND NOT BEFORE
--  ---------------------------------------------------------------------------
--  Phase 1 dedups concepts by exact name_key plus trigram similarity. That
--  handles casing, spacing and typos. It does not handle synonyms: "self-
--  attention" and "intra-attention" are the same idea and share almost no
--  trigrams, so they become two rows.
--
--  The signal to apply this file is that failure showing up in real data —
--  a concepts table with visible synonym clusters, or a product requirement
--  for "related concepts" that name matching demonstrably cannot serve.
--  Not before. Everything here is additive and takes minutes to apply.
--
--  ---------------------------------------------------------------------------
--  EMBEDDING DIMENSION — THE ONE VALUE YOU MUST SET
--  ---------------------------------------------------------------------------
--  Set this to match the model you have actually chosen, on the line below.
--  It is interpolated into concepts.embedding and appears nowhere else.
--
--      bge-base / e5-base / text-embedding-3-small (768 mode) ....  768
--      text-embedding-3-small (default) / ada-002 ................ 1536
--      text-embedding-3-large / voyage-3-large ................... 3072
--
--  There is no safe default here, which is exactly why this column is not in
--  001_schema.sql. Changing the width later is a rewrite, not an ALTER TYPE:
--
--      ALTER TABLE concepts ADD COLUMN embedding_new vector(<new dim>);
--      -- backfill, drop the old column, rename, rebuild the HNSW index.
--
--  If your client does not support psql variables, replace the single token
--  :embedding_dim with a literal.
-- =============================================================================

\set ON_ERROR_STOP on
\set embedding_dim 1536

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. EXTENSION
-- -----------------------------------------------------------------------------
-- This is the dependency Phase 1 exists to avoid taking early: pgvector must
-- be installed in every environment that runs this migration, CI included.

CREATE EXTENSION IF NOT EXISTS vector;


-- -----------------------------------------------------------------------------
-- 2. CONCEPT EMBEDDINGS
-- -----------------------------------------------------------------------------
-- All three columns are NULLable and start NULL. Backfill is a separate job,
-- and a concept without an embedding stays fully usable in the meantime —
-- every Phase 1 query ignores these columns entirely.

ALTER TABLE concepts
    ADD COLUMN embedding       vector(:embedding_dim),
    ADD COLUMN embedding_model text,
    ADD COLUMN embedded_at     timestamptz;

COMMENT ON COLUMN concepts.embedding IS
  'pgvector column. Dimension is declared once via :embedding_dim at the top of '
  '003_vectors.sql. Store L2-normalised vectors and query with the cosine '
  'operator <=>.';
COMMENT ON COLUMN concepts.embedding_model IS
  'Which model produced the embedding. Required whenever embedding is set, so a '
  'model change can be detected and backfilled.';
COMMENT ON COLUMN concepts.embedded_at IS
  'When the embedding was computed. Lets a backfill job find stale rows after a '
  'model change without re-embedding everything.';

-- An embedding without provenance cannot be safely re-used or migrated: you
-- cannot tell whether it is comparable to the next one you compute.
-- Both hold trivially over the existing rows, where all three are NULL.
ALTER TABLE concepts
    ADD CONSTRAINT concepts_embedding_provenance
        CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    ADD CONSTRAINT concepts_embedded_at_present
        CHECK ((embedding IS NULL) = (embedded_at IS NULL));

COMMIT;


-- =============================================================================
-- 3. HNSW INDEX
-- =============================================================================
-- HNSW rather than IVFFlat, for this table specifically:
--
--   * concepts is a vocabulary that grows incrementally, one concept at a
--     time, forever. IVFFlat must be trained on a representative sample and
--     its list assignment degrades as the distribution shifts, so it needs
--     periodic REINDEX. HNSW builds incrementally and never needs retraining.
--   * The table is small (thousands to low millions of rows). HNSW's higher
--     build cost and memory footprint — its weakness at hundreds of millions
--     of rows — does not apply here.
--   * The queries are latency-sensitive and interactive (dedup on insert,
--     "related concepts" on read), and HNSW gives materially better
--     recall-per-millisecond at high recall targets.
--
-- vector_cosine_ops because concept embeddings are compared by direction, not
-- magnitude. Query with the matching operator or the index will not be used.
--
-- Note there is no WHERE clause on this index. A partial index
-- (WHERE embedding IS NOT NULL) would only be usable by queries that repeat
-- that predicate; pgvector already excludes NULLs from the index anyway.
--
-- CONCURRENTLY, and outside the transaction above, because by the time you
-- run this file the concepts table is live and taking writes. A plain CREATE
-- INDEX takes an ACCESS EXCLUSIVE lock and blocks every insert for the
-- duration of the build. If this fails it leaves an INVALID index behind:
-- DROP INDEX concepts_embedding_hnsw_idx, then retry.

CREATE INDEX CONCURRENTLY IF NOT EXISTS concepts_embedding_hnsw_idx
    ON concepts USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

COMMENT ON INDEX concepts_embedding_hnsw_idx IS
  'HNSW / cosine ANN index over concept embeddings. m=16, ef_construction=64 '
  'are pgvector defaults and are appropriate up to a few million concepts.';


-- =============================================================================
-- 4. QUERY PATTERNS THIS UNLOCKS
-- -----------------------------------------------------------------------------
-- Left as comments: every one needs a query vector, which only the embedding
-- model can produce. $1 is a vector(:embedding_dim) bound by the application.
--
--   Nearest concepts — "related concepts" in the UI:
--
--     SET hnsw.ef_search = 100;   -- default 40; raise for higher recall
--     SELECT concept_id, name, 1 - (embedding <=> $1) AS similarity
--       FROM concepts
--      ORDER BY embedding <=> $1
--      LIMIT 10;
--
--   Semantic dedup before insert — the Phase 1 gap this closes. Run it after
--   the exact name_key lookup misses and before creating a new row:
--
--     SELECT concept_id, name, 1 - (embedding <=> $1) AS similarity
--       FROM concepts
--      WHERE embedding <=> $1 < 0.15      -- ~0.85 cosine similarity
--      ORDER BY embedding <=> $1
--      LIMIT 5;
--
--   Rows needing a backfill after a model change:
--
--     SELECT concept_id, name
--       FROM concepts
--      WHERE embedding IS NULL
--         OR embedding_model IS DISTINCT FROM 'your-current-model'
--      ORDER BY concept_id
--      LIMIT 500;
--
-- =============================================================================
-- Post-install note
-- -----------------------------------------------------------------------------
-- Build the HNSW index faster on a large backfill by raising the build memory
-- first (outside a transaction):
--     SET maintenance_work_mem = '2GB';
--     SET max_parallel_maintenance_workers = 4;
--
-- Prefer to backfill embeddings BEFORE creating the index on a large table:
-- bulk-inserting into an existing HNSW index is slower than building it once
-- over populated rows.
-- =============================================================================
