-- =============================================================================
--  Think Tree — concept graph
--
--  PHASE 3 — directed, typed, evidence-bearing edges between concepts
--  Requires: db/001_schema.sql. Independent of Phase 2.
--
--  Apply with:
--      psql -d your_database -v ON_ERROR_STOP=1 -f db/004_relationships.sql
--
--  ---------------------------------------------------------------------------
--  APPLY THIS WHEN, AND NOT BEFORE
--  ---------------------------------------------------------------------------
--  Phase 1 already stores a graph: generations form a tree, and concepts are
--  reachable from generations. What it cannot express is a relationship
--  BETWEEN two concepts that no single user session traced —
--
--      Transformer --uses-->     Attention
--      Attention   --contains--> Query
--
--  The signal to apply this file is a product question about the structure of
--  the knowledge itself rather than one user's path through it: "what should
--  I learn before this", "what does this depend on", "show me the map".
--  If every question you have is answered by walking the generation tree, the
--  edges are cost without benefit — they need an extractor, a vocabulary and
--  a curation story that the tree does not.
--
--  ---------------------------------------------------------------------------
--  ON GRAPH DATABASES
--  ---------------------------------------------------------------------------
--  This is a graph in PostgreSQL, not a graph database, and that is deliberate.
--  A recursive CTE over an indexed edge table handles the traversal depths this
--  product asks for (2-4 hops) comfortably, and keeps edges in the same
--  transaction and the same backup as the generations that evidence them.
--
--  What would actually justify a dedicated graph store is variable-length
--  traversal over many hops, shortest-path queries, or pattern matching over
--  the edge structure — none of which recursive SQL expresses well. Reach for
--  it when a query, not an architecture diagram, demands it.
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. concept_relationships
-- -----------------------------------------------------------------------------
-- One row per assertion, not per edge: if three different generations all say
-- "Transformer uses Attention", you get three rows with independent confidence
-- and evidence. Collapse them with DISTINCT or an aggregate when you want the
-- deduplicated graph. This keeps provenance intact, which a single canonical
-- edge row would throw away.

CREATE TABLE concept_relationships (
    relationship_id      uuid        PRIMARY KEY DEFAULT uuid_generate_v7(),

    source_concept_id    uuid        NOT NULL
                                     REFERENCES concepts (concept_id)
                                     ON DELETE CASCADE,
    target_concept_id    uuid        NOT NULL
                                     REFERENCES concepts (concept_id)
                                     ON DELETE CASCADE,

    -- Lowercase snake_case, open vocabulary. Suggested starting set:
    -- uses, contains, is_a, part_of, requires, related_to, contrasts_with.
    -- Format is constrained; the vocabulary deliberately is not.
    relationship_type    text        NOT NULL,

    confidence           real,

    -- The generation this was extracted from. NULL means curated/seeded by
    -- hand rather than derived. CASCADE: if the evidence is purged, so is the
    -- derived assertion.
    source_generation_id uuid        REFERENCES generations (generation_id)
                                     ON DELETE CASCADE,

    evidence_snippet     text,

    metadata             jsonb       NOT NULL DEFAULT '{}'::jsonb,
    created_at           timestamptz NOT NULL DEFAULT now(),
    updated_at           timestamptz NOT NULL DEFAULT now(),

    CONSTRAINT concept_relationships_no_self_edge
        CHECK (source_concept_id <> target_concept_id),
    CONSTRAINT concept_relationships_type_format
        CHECK (relationship_type ~ '^[a-z][a-z0-9_]{0,63}$'),
    CONSTRAINT concept_relationships_confidence_range
        CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    CONSTRAINT concept_relationships_evidence_length
        CHECK (evidence_snippet IS NULL OR char_length(evidence_snippet) <= 4000),
    CONSTRAINT concept_relationships_metadata_is_object
        CHECK (jsonb_typeof(metadata) = 'object'),
    CONSTRAINT concept_relationships_updated_after_created
        CHECK (updated_at >= created_at),

    -- One assertion per (edge, generation). NULLS NOT DISTINCT (PostgreSQL 15+)
    -- makes this also cover curated rows, where source_generation_id is NULL —
    -- without it, NULLs compare as distinct and duplicates would slip through.
    --
    -- On PostgreSQL 14 and earlier, drop this constraint and use two partial
    -- unique indexes instead:
    --   CREATE UNIQUE INDEX ... ON concept_relationships
    --     (source_concept_id, target_concept_id, relationship_type, source_generation_id)
    --     WHERE source_generation_id IS NOT NULL;
    --   CREATE UNIQUE INDEX ... ON concept_relationships
    --     (source_concept_id, target_concept_id, relationship_type)
    --     WHERE source_generation_id IS NULL;
    CONSTRAINT concept_relationships_assertion_uq
        UNIQUE NULLS NOT DISTINCT
        (source_concept_id, target_concept_id, relationship_type, source_generation_id)
);

COMMENT ON TABLE concept_relationships IS
  'Directed, typed, evidence-bearing edges between canonical concepts. One row '
  'per assertion so provenance survives; DISTINCT the first three columns for '
  'the deduplicated graph.';
COMMENT ON COLUMN concept_relationships.relationship_type IS
  'Open vocabulary, lowercase snake_case. Symmetric relations should be stored '
  'in one canonical direction, or as two rows, by application convention.';
COMMENT ON COLUMN concept_relationships.source_generation_id IS
  'Generation the relationship was extracted from. NULL for curated edges.';

CREATE INDEX concept_relationships_source_idx
    ON concept_relationships (source_concept_id, relationship_type);

CREATE INDEX concept_relationships_target_idx
    ON concept_relationships (target_concept_id, relationship_type);

-- Provenance lookups, and the index the generations cascade needs.
CREATE INDEX concept_relationships_generation_idx
    ON concept_relationships (source_generation_id)
    WHERE source_generation_id IS NOT NULL;

CREATE TRIGGER concept_relationships_set_updated_at
    BEFORE UPDATE ON concept_relationships
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- -----------------------------------------------------------------------------
-- 2. EXAMPLE DATA
-- -----------------------------------------------------------------------------
-- The two assertions the extractor read out of G001, plus one from G002, in
-- the db/002_example.sql fixture. Each INSERT is guarded by an EXISTS on its
-- evidencing generation, so this section is a no-op on a database where the
-- fixture was never applied.

INSERT INTO concept_relationships
  (source_concept_id, target_concept_id, relationship_type, confidence,
   source_generation_id, evidence_snippet)
SELECT v.src, v.tgt, v.rel, v.conf, v.gen, v.evidence
  FROM (VALUES
    ('01950003-0000-7000-8000-000000000001'::uuid,
     '01950003-0000-7000-8000-000000000002'::uuid,
     'uses', 0.95::real, '01950002-0000-7000-8000-000000000001'::uuid,
     'A Transformer processes a sequence in parallel using Attention'),
    ('01950003-0000-7000-8000-000000000001'::uuid,
     '01950003-0000-7000-8000-000000000003'::uuid,
     'contains', 0.90::real, '01950002-0000-7000-8000-000000000001'::uuid,
     'An Encoder maps the input to contextual representations'),
    ('01950003-0000-7000-8000-000000000002'::uuid,
     '01950003-0000-7000-8000-000000000004'::uuid,
     'contains', 0.93::real, '01950002-0000-7000-8000-000000000002'::uuid,
     'Attention scores a Query against a set of keys')
  ) AS v(src, tgt, rel, conf, gen, evidence)
 WHERE EXISTS (SELECT 1 FROM generations g WHERE g.generation_id = v.gen)
ON CONFLICT ON CONSTRAINT concept_relationships_assertion_uq DO NOTHING;

COMMIT;


-- =============================================================================
--  WHAT THE GRAPH ANSWERS THAT THE TREE CANNOT
-- =============================================================================

\echo ''
\echo '=== 1. The concept graph, deduplicated across assertions ==='

SELECT s.name AS source, r.relationship_type, t.name AS target,
       count(*)          AS asserted_by_generations,
       max(r.confidence) AS best_confidence
  FROM concept_relationships r
  JOIN concepts s ON s.concept_id = r.source_concept_id
  JOIN concepts t ON t.concept_id = r.target_concept_id
 GROUP BY s.name, r.relationship_type, t.name
 ORDER BY source, relationship_type;


\echo ''
\echo '=== 2. Everything reachable from Transformer, to 3 hops ==='
\echo '    (the traversal no generation tree contains: these concepts were'
\echo '     never explored in sequence by any one user)'

WITH RECURSIVE reachable AS (
    SELECT r.target_concept_id AS concept_id,
           1                   AS hops,
           r.relationship_type AS via,
           ARRAY[r.source_concept_id, r.target_concept_id] AS visited
      FROM concept_relationships r
     WHERE r.source_concept_id = '01950003-0000-7000-8000-000000000001'

    UNION ALL

    SELECT r.target_concept_id,
           x.hops + 1,
           r.relationship_type,
           x.visited || r.target_concept_id
      FROM concept_relationships r
      JOIN reachable x ON r.source_concept_id = x.concept_id
     -- The cycle guard. Unlike generations, whose immutability and strictly
     -- increasing depth make cycles structurally impossible, concept edges
     -- are user-supplied and CAN form loops. Without this the CTE runs forever.
     WHERE NOT r.target_concept_id = ANY (x.visited)
       AND x.hops < 3
)
SELECT DISTINCT ON (concept_id)
       c.name, x.hops, x.via
  FROM reachable x
  JOIN concepts c USING (concept_id)
 ORDER BY concept_id, hops;
