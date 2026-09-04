-- =============================================================================
--  Think Tree — worked example
--
--  PHASE 1 — requires only db/001_schema.sql
--
--  Builds session S001 and shows how the schema answers every tree question
--  the design has to support. Safe to run against a scratch database; it
--  creates only its own fixed-UUID rows.
--
--  The fixture is reused by db/004_relationships.sql, whose Phase 3 example
--  hangs concept edges off these same generations if they are present.
--
--      psql -d your_database -v ON_ERROR_STOP=1 -f db/002_example.sql
--
--  The tree:
--
--      S001
--       └── G001  Transformer            depth 0   (typed query, no concept)
--            ├── G002  Attention         depth 1   (clicked "Attention")
--            │    └── G004  Query        depth 2   (clicked "Query")
--            └── G003  Encoder           depth 1   (clicked "Encoder")
--                 └── G005  Embedding    depth 2   (clicked "Embedding")
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

-- Fixed ids so the example is readable and re-runnable.
--   session      01950001-...-0001
--   generations  01950002-...-000N   (N = 1..5, i.e. G001..G005)
--   concepts     01950003-...-000N   (N = 1..6)

-- -----------------------------------------------------------------------------
-- Canonical concepts — created once, reused by every session forever.
-- -----------------------------------------------------------------------------
INSERT INTO concepts (concept_id, name, concept_type, description) VALUES
  ('01950003-0000-7000-8000-000000000001', 'Transformer',     'architecture',   'Sequence model built on self-attention rather than recurrence.'),
  ('01950003-0000-7000-8000-000000000002', 'Attention',       'mechanism',      'Weighted aggregation over a sequence based on learned relevance.'),
  ('01950003-0000-7000-8000-000000000003', 'Encoder',         'component',      'Stack that maps an input sequence to contextual representations.'),
  ('01950003-0000-7000-8000-000000000004', 'Query',           'data_structure', 'Vector compared against keys to produce attention weights.'),
  ('01950003-0000-7000-8000-000000000005', 'Embedding',       'representation', 'Dense vector representation of a discrete token.'),
  ('01950003-0000-7000-8000-000000000006', 'Neural Network',  'architecture',   'Layered composition of differentiable transformations.');

-- Dedup is enforced on the generated name_key, so a second session that
-- extracts "  attention " resolves to the same row:
--
--   INSERT INTO concepts (name) VALUES ('  attention ')
--   ON CONFLICT (name_key) DO UPDATE SET name = concepts.name
--   RETURNING concept_id;

-- -----------------------------------------------------------------------------
-- The session
-- -----------------------------------------------------------------------------
INSERT INTO sessions (session_id, user_id, title, metadata) VALUES
  ('01950001-0000-7000-8000-000000000001',
   'user_abhinav',
   'How does a Transformer work?',
   '{"client": "web", "locale": "en"}'::jsonb);

-- -----------------------------------------------------------------------------
-- G001 — root. Typed query, so parent_generation_id and concept_id are NULL
--        and depth is 0 (assigned by trigger).
-- -----------------------------------------------------------------------------
INSERT INTO generations
  (generation_id, session_id, parent_generation_id, concept_id,
   user_query, response_text, model_name, prompt_version, metadata)
VALUES
  ('01950002-0000-7000-8000-000000000001',
   '01950001-0000-7000-8000-000000000001',
   NULL,
   NULL,
   'How does a Transformer work?',
   'A Transformer processes a sequence in parallel using Attention instead of '
   'recurrence. An Encoder maps the input to contextual representations, and '
   'attention lets every position read from every other position directly.',
   'openai/gpt-oss-120b',
   'explain@v3',
   '{"tokens_in": 18, "tokens_out": 412, "latency_ms": 2310}'::jsonb);

-- Concepts found in G001 — these are what the user can click.
INSERT INTO generation_concepts
  (generation_id, concept_id, relevance_score, occurrences, spans,
   extraction_method, extraction_version)
VALUES
  ('01950002-0000-7000-8000-000000000001', '01950003-0000-7000-8000-000000000001', 0.98, 1, '[{"start": 2,   "end": 13}]'::jsonb, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000001', '01950003-0000-7000-8000-000000000002', 0.91, 2, '[{"start": 62,  "end": 71}]'::jsonb, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000001', '01950003-0000-7000-8000-000000000003', 0.86, 1, '[{"start": 101, "end": 108}]'::jsonb, 'llm_span_tagger', 'v2');

INSERT INTO summaries (generation_id, summary_text, model_name, prompt_version)
VALUES
  ('01950002-0000-7000-8000-000000000001',
   E'Transformers replace recurrence with attention.\n'
   'Every position can read from every other position directly.\n'
   'The encoder turns input tokens into contextual representations.',
   'openai/gpt-oss-120b', 'summarise@v1');

-- The extractor also read two relationships out of G001 — Transformer uses
-- Attention, Transformer contains Encoder. Those are Phase 3; they are seeded
-- by db/004_relationships.sql, which owns the table that holds them.

-- -----------------------------------------------------------------------------
-- G002 — user clicked "Attention" inside G001.
--        parent = G001, concept_id = Attention, depth becomes 1.
-- -----------------------------------------------------------------------------
INSERT INTO generations
  (generation_id, session_id, parent_generation_id, concept_id,
   user_query, response_text, model_name, prompt_version)
VALUES
  ('01950002-0000-7000-8000-000000000002',
   '01950001-0000-7000-8000-000000000001',
   '01950002-0000-7000-8000-000000000001',
   '01950003-0000-7000-8000-000000000002',
   'Tell me more about Attention',
   'Attention scores a Query against a set of keys, then uses the resulting '
   'weights to average the corresponding values.',
   'openai/gpt-oss-120b', 'explain@v3');

INSERT INTO generation_concepts
  (generation_id, concept_id, relevance_score, extraction_method, extraction_version)
VALUES
  ('01950002-0000-7000-8000-000000000002', '01950003-0000-7000-8000-000000000002', 0.99, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000002', '01950003-0000-7000-8000-000000000004', 0.94, 'llm_span_tagger', 'v2');

-- -----------------------------------------------------------------------------
-- G003 — user clicked "Encoder" inside G001. Sibling of G002, also depth 1.
-- -----------------------------------------------------------------------------
INSERT INTO generations
  (generation_id, session_id, parent_generation_id, concept_id,
   user_query, response_text, model_name, prompt_version)
VALUES
  ('01950002-0000-7000-8000-000000000003',
   '01950001-0000-7000-8000-000000000001',
   '01950002-0000-7000-8000-000000000001',
   '01950003-0000-7000-8000-000000000003',
   'Tell me more about Encoder',
   'The Encoder is a stack of identical layers. Each layer takes an Embedding '
   'of the input tokens and refines it with self-attention and a feed-forward '
   'network.',
   'openai/gpt-oss-120b', 'explain@v3');

INSERT INTO generation_concepts
  (generation_id, concept_id, relevance_score, extraction_method, extraction_version)
VALUES
  ('01950002-0000-7000-8000-000000000003', '01950003-0000-7000-8000-000000000003', 0.99, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000003', '01950003-0000-7000-8000-000000000005', 0.88, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000003', '01950003-0000-7000-8000-000000000006', 0.61, 'llm_span_tagger', 'v2');

-- -----------------------------------------------------------------------------
-- G004 — user clicked "Query" inside G002. depth 2.
-- G005 — user clicked "Embedding" inside G003. depth 2.
-- -----------------------------------------------------------------------------
INSERT INTO generations
  (generation_id, session_id, parent_generation_id, concept_id,
   user_query, response_text, model_name, prompt_version)
VALUES
  ('01950002-0000-7000-8000-000000000004',
   '01950001-0000-7000-8000-000000000001',
   '01950002-0000-7000-8000-000000000002',
   '01950003-0000-7000-8000-000000000004',
   'Tell me more about Query',
   'A Query is the projection of the current position that is compared against '
   'every key to decide how much of each value to read.',
   'openai/gpt-oss-120b', 'explain@v3'),

  ('01950002-0000-7000-8000-000000000005',
   '01950001-0000-7000-8000-000000000001',
   '01950002-0000-7000-8000-000000000003',
   '01950003-0000-7000-8000-000000000005',
   'Tell me more about Embedding',
   'An Embedding maps each discrete token to a dense vector that the model can '
   'operate on continuously.',
   'openai/gpt-oss-120b', 'explain@v3');

INSERT INTO generation_concepts
  (generation_id, concept_id, relevance_score, extraction_method, extraction_version)
VALUES
  ('01950002-0000-7000-8000-000000000004', '01950003-0000-7000-8000-000000000004', 0.99, 'llm_span_tagger', 'v2'),
  ('01950002-0000-7000-8000-000000000005', '01950003-0000-7000-8000-000000000005', 0.99, 'llm_span_tagger', 'v2');

COMMIT;


-- =============================================================================
--  TREE RECONSTRUCTION — the required access patterns
--
--  Every one of these is a recursive CTE or a plain join. No extension, no
--  index type beyond B-tree and the trigram GIN. This is the Phase 1 claim,
--  demonstrated rather than asserted.
-- =============================================================================

\echo ''
\echo '=== 1. The whole session as a tree (recursive descent from the root) ==='

WITH RECURSIVE tree AS (
    SELECT g.generation_id, g.parent_generation_id, g.depth,
           g.user_query, g.concept_id,
           ARRAY[g.created_at] AS sort_path
      FROM generations g
     WHERE g.session_id = '01950001-0000-7000-8000-000000000001'
       AND g.parent_generation_id IS NULL

    UNION ALL

    SELECT c.generation_id, c.parent_generation_id, c.depth,
           c.user_query, c.concept_id,
           t.sort_path || c.created_at
      FROM generations c
      JOIN tree t ON c.parent_generation_id = t.generation_id
)
SELECT repeat('    ', depth) || '- ' || user_query AS exploration_tree,
       depth,
       COALESCE(co.name, '(root query)')           AS explored_concept
  FROM tree
  LEFT JOIN concepts co USING (concept_id)
 ORDER BY sort_path;


\echo ''
\echo '=== 2. Path from root to G004 (ancestor walk up parent_generation_id) ==='

WITH RECURSIVE path AS (
    SELECT generation_id, parent_generation_id, depth, user_query
      FROM generations
     WHERE generation_id = '01950002-0000-7000-8000-000000000004'

    UNION ALL

    SELECT p.generation_id, p.parent_generation_id, p.depth, p.user_query
      FROM generations p
      JOIN path ON path.parent_generation_id = p.generation_id
)
SELECT string_agg(user_query, '  ->  ' ORDER BY depth) AS root_to_leaf
  FROM path;


\echo ''
\echo '=== 3. Direct children of G001 ==='

SELECT g.generation_id, g.depth, c.name AS explored_concept, g.user_query
  FROM generations g
  LEFT JOIN concepts c USING (concept_id)
 WHERE g.parent_generation_id = '01950002-0000-7000-8000-000000000001'
 ORDER BY g.created_at;


\echo ''
\echo '=== 4. Parent of G004 ==='

SELECT p.generation_id, p.depth, p.user_query
  FROM generations child
  JOIN generations p ON p.generation_id = child.parent_generation_id
 WHERE child.generation_id = '01950002-0000-7000-8000-000000000004';


\echo ''
\echo '=== 5. Every concept touched in the session, and how ==='

SELECT c.name,
       c.concept_type,
       count(DISTINCT gc.generation_id)                              AS appears_in,
       max(gc.relevance_score)                                       AS best_relevance,
       bool_or(g.concept_id IS NOT DISTINCT FROM c.concept_id)       AS was_explored
  FROM generation_concepts gc
  JOIN generations g  ON g.generation_id = gc.generation_id
  JOIN concepts    c  ON c.concept_id    = gc.concept_id
 WHERE g.session_id = '01950001-0000-7000-8000-000000000001'
 GROUP BY c.concept_id, c.name, c.concept_type
 ORDER BY appears_in DESC, best_relevance DESC;


\echo ''
\echo '=== 6. Concepts across sessions (why concepts is canonical) ==='

SELECT c.name,
       count(DISTINCT g.session_id) AS sessions,
       count(*)                     AS mentions
  FROM generation_concepts gc
  JOIN generations g ON g.generation_id = gc.generation_id
  JOIN concepts    c ON c.concept_id    = gc.concept_id
 GROUP BY c.concept_id, c.name
 ORDER BY sessions DESC, mentions DESC;


\echo ''
\echo '=== 7. Latest summary per generation ==='

SELECT DISTINCT ON (s.generation_id)
       s.generation_id, s.summary_kind, s.version, s.summary_text
  FROM summaries s
 ORDER BY s.generation_id, s.summary_kind, s.version DESC;
