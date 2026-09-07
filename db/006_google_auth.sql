BEGIN;

ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE users DROP CONSTRAINT IF EXISTS ck_users_hash_is_hashed;
ALTER TABLE users ADD CONSTRAINT ck_users_hash_is_hashed
    CHECK (password_hash IS NULL OR password_hash LIKE '$argon2%');
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_subject TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_google_subject
    ON users (google_subject) WHERE google_subject IS NOT NULL;

CREATE TABLE IF NOT EXISTS auth_oauth_states (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    state_hash  CHAR(64)    NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    CONSTRAINT ck_auth_oauth_states_expiry CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS ix_auth_oauth_states_expires
    ON auth_oauth_states (expires_at);

CREATE TABLE IF NOT EXISTS auth_oauth_states (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    state_hash  CHAR(64)    NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    CONSTRAINT ck_auth_oauth_states_expiry CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS ix_auth_oauth_states_expires
    ON auth_oauth_states (expires_at);

COMMIT;
