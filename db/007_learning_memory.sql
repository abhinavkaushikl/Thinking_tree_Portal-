BEGIN;

ALTER TABLE sessions
    ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES users(id) ON DELETE CASCADE;

CREATE INDEX IF NOT EXISTS sessions_owner_updated_idx
    ON sessions (owner_id, updated_at DESC)
    WHERE owner_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS learning_events (
    event_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id            UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    learning_session_id UUID NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    event_type          TEXT NOT NULL,
    topic               TEXT,
    concept_id          UUID REFERENCES concepts(concept_id) ON DELETE SET NULL,
    query               TEXT,
    metadata            JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT learning_events_type_not_blank CHECK (btrim(event_type) <> ''),
    CONSTRAINT learning_events_metadata_object CHECK (jsonb_typeof(metadata) = 'object')
);

CREATE INDEX IF NOT EXISTS learning_events_owner_created_idx
    ON learning_events (owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS learning_events_session_created_idx
    ON learning_events (learning_session_id, created_at DESC);
CREATE INDEX IF NOT EXISTS learning_events_concept_idx
    ON learning_events (concept_id, created_at DESC)
    WHERE concept_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS user_concepts (
    owner_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    concept_id       UUID NOT NULL REFERENCES concepts(concept_id) ON DELETE CASCADE,
    exposure_count   INTEGER NOT NULL DEFAULT 0,
    question_count   INTEGER NOT NULL DEFAULT 0,
    view_count       INTEGER NOT NULL DEFAULT 0,
    revisit_count    INTEGER NOT NULL DEFAULT 0,
    mastery_score    REAL NOT NULL DEFAULT 0,
    confidence_score REAL NOT NULL DEFAULT 0,
    status           TEXT NOT NULL DEFAULT 'discovered',
    first_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    metadata         JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, concept_id),
    CONSTRAINT user_concepts_mastery_range CHECK (mastery_score BETWEEN 0 AND 1),
    CONSTRAINT user_concepts_confidence_range CHECK (confidence_score BETWEEN 0 AND 1),
    CONSTRAINT user_concepts_status_valid CHECK (status IN ('discovered', 'learning', 'familiar', 'mastered', 'needs_review')),
    CONSTRAINT user_concepts_metadata_object CHECK (jsonb_typeof(metadata) = 'object')
);

CREATE INDEX IF NOT EXISTS user_concepts_owner_recent_idx
    ON user_concepts (owner_id, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS user_concepts_owner_mastery_idx
    ON user_concepts (owner_id, mastery_score ASC, last_seen_at DESC);

DROP TRIGGER IF EXISTS user_concepts_set_updated_at ON user_concepts;
CREATE TRIGGER user_concepts_set_updated_at
    BEFORE UPDATE ON user_concepts
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

COMMIT;