-- =============================================================================
--  006 — generation_terms: inline term extraction storage
--
--  The LLM produces terms alongside course content (via TERM_EXTRACTION_SUFFIX).
--  term_parser.py splits the output, and this table holds the result.
--
--  Separate from the NLP service's `concepts` / `generation_concepts` tables:
--  those are cross-session canonical vocabulary; these are per-generation,
--  session-scoped markers that power the clickable reading surface.
-- =============================================================================

\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS generation_terms (
    term_id          uuid        PRIMARY KEY DEFAULT uuid_generate_v7(),

    generation_id    uuid        NOT NULL
                                 REFERENCES generations (generation_id)
                                 ON DELETE CASCADE,

    -- Self-referencing: a term found inside another term's explanation.
    -- NULL for page-level terms (extracted from the course/drill-down).
    parent_term_id   uuid        REFERENCES generation_terms (term_id)
                                 ON DELETE CASCADE,

    term             text        NOT NULL,
    definition       text,
    relevance        text,
    context          text,
    difficulty       text,
    position         integer,

    -- Filled by the second agent when the reader clicks this term.
    explanation      text,
    explained_at     timestamptz,

    -- 0 for page-level terms, parent.depth + 1 for nested terms.
    depth            integer     NOT NULL DEFAULT 0,

    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),

    -- One term name per generation. Re-extraction upserts, child terms with
    -- the same name in the same generation update rather than duplicate.
    CONSTRAINT generation_term_uq UNIQUE (generation_id, term)
);

-- Session-scoped term lookups join through generations.
CREATE INDEX IF NOT EXISTS generation_terms_generation_idx
    ON generation_terms (generation_id);

-- Children of a term (for the panel's nested list).
CREATE INDEX IF NOT EXISTS generation_terms_parent_idx
    ON generation_terms (parent_term_id)
    WHERE parent_term_id IS NOT NULL;


-- Derive depth from parent, same pattern as generations_enforce_tree.
CREATE OR REPLACE FUNCTION generation_terms_set_depth()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    parent_depth integer;
BEGIN
    IF NEW.parent_term_id IS NULL THEN
        NEW.depth := 0;
        RETURN NEW;
    END IF;

    SELECT t.depth INTO parent_depth
      FROM generation_terms t
     WHERE t.term_id = NEW.parent_term_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'parent term % does not exist', NEW.parent_term_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;

    NEW.depth := parent_depth + 1;
    RETURN NEW;
END;
$$;

CREATE TRIGGER generation_terms_set_depth
    BEFORE INSERT ON generation_terms
    FOR EACH ROW EXECUTE FUNCTION generation_terms_set_depth();

COMMIT;
