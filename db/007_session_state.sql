-- Fallback session store, used only when Redis rejects a write.
--
-- The API creates this table itself on first use (services/session_service.py),
-- so applying it by hand is optional. It is kept here so the schema is
-- reviewable and can be provisioned ahead of time.

CREATE TABLE IF NOT EXISTS session_state (
    session_id text        PRIMARY KEY,
    state      jsonb       NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS session_state_expires_idx ON session_state (expires_at);
