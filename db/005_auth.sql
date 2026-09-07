-- =============================================================================
--  Think Tree — authentication
--
--  PHASE 4 — ACCOUNTS AND SESSIONS
--  PostgreSQL 15+ · additive · no dependency on 002/003/004
--
--  Apply with:
--      psql -d thinktree -v ON_ERROR_STOP=1 -f db/005_auth.sql
--
--  Idempotent: every statement is IF NOT EXISTS or CREATE OR REPLACE, so
--  re-running it against a database that already has auth is a no-op rather
--  than an error. That is what makes it safe to put in a startup script.
--
--  ---------------------------------------------------------------------------
--  WHY auth_sessions AND NOT sessions
--  ---------------------------------------------------------------------------
--  `sessions` is already taken, by 001_schema.sql, and it means something else
--  entirely: one row per exploration a reader starts, holding a topic and a
--  tree of generations. Reusing that name for login state would collide on the
--  first migration and confuse every query afterwards. Login state lives in
--  `auth_sessions`; the two are unrelated and are joined by nothing today.
--
--  ---------------------------------------------------------------------------
--  ON sessions.user_id
--  ---------------------------------------------------------------------------
--  `sessions.user_id` already exists as TEXT and currently holds values like
--  'user_abhinav'. It is deliberately NOT converted to a foreign key here.
--  Doing so would either orphan the rows already in that table or require a
--  data migration whose correct answer depends on product decisions nobody has
--  made yet — specifically, who owns the explorations created before accounts
--  existed. Adding the constraint later is one ALTER; guessing wrong now is a
--  restore. See the note at the end of this file.
-- =============================================================================

BEGIN;

-- gen_random_uuid() lives in pgcrypto on older servers and in core from 13+.
-- Requested explicitly so this file does not depend on which one is installed.
CREATE EXTENSION IF NOT EXISTS pgcrypto;


-- -----------------------------------------------------------------------------
--  users
-- -----------------------------------------------------------------------------
--  The public identifier is a UUID, not a sequence. A serial id leaks how many
--  accounts exist and how fast they are being created, and makes enumeration
--  trivial for anything that ever puts an id in a URL.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              UUID         PRIMARY KEY DEFAULT gen_random_uuid(),

    -- 320 is the RFC-5321 maximum (64 local + @ + 255 domain). Stored already
    -- normalised — trimmed and lowercased — by the repository, so the UNIQUE
    -- constraint is what actually prevents two accounts differing only in case.
    email           VARCHAR(320) NOT NULL,

    -- An argon2id encoded hash: algorithm, parameters and salt are all inside
    -- the string. TEXT rather than a fixed width because those parameters are
    -- expected to change as hardware does, and a CHAR(n) would have to be
    -- migrated when they do.
    password_hash   TEXT,

    google_subject  TEXT,

    name            TEXT,

    email_verified  BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    last_login_at   TIMESTAMPTZ,

    CONSTRAINT ck_users_email_not_blank CHECK (length(btrim(email)) > 0),
    -- Cheap structural sanity at the storage layer. The real validation is in
    -- Pydantic; this exists so a bad write from any other client still fails.
    CONSTRAINT ck_users_email_shape     CHECK (email LIKE '%_@_%.__%'),
    -- An argon2 hash always starts with its algorithm marker. This makes it
    -- impossible to write a plaintext password into the column by accident.
    CONSTRAINT ck_users_hash_is_hashed  CHECK (password_hash IS NULL OR password_hash LIKE '$argon2%')
);

-- Case-insensitive uniqueness. The repository lowercases before writing, so
-- this is belt and braces — but it is the braces that hold when some future
-- caller forgets.
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_email_lower ON users (lower(email));

-- Existing deployments may have applied this migration before Google support.
-- CREATE TABLE IF NOT EXISTS does not alter an existing table, so keep these
-- changes explicitly additive and safe to run repeatedly.
ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS google_subject TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_users_google_subject
    ON users (google_subject) WHERE google_subject IS NOT NULL;


-- -----------------------------------------------------------------------------
--  auth_sessions
-- -----------------------------------------------------------------------------
--  Server-side sessions. The cookie carries an opaque random token; this table
--  is the only place that can turn it into a user.
--
--  The token is stored HASHED. A session token is a bearer credential — anyone
--  holding it is the user — so a leaked database dump of plaintext tokens is a
--  leak of every live login. SHA-256 is correct here and bcrypt/argon2 is not:
--  the token is 256 bits of CSPRNG output, so there is no dictionary to attack
--  and nothing for a slow hash to buy.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auth_sessions (
    id            UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id       UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    -- sha256 hex of the token the client holds. Never the token itself.
    token_hash    CHAR(64)    NOT NULL,

    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Absolute expiry. Idle expiry is enforced against last_used_at in the
    -- repository, because it depends on configuration rather than on the row.
    expires_at    TIMESTAMPTZ NOT NULL,

    -- Kept for the user's own "where am I signed in" view later, and for
    -- incident response. Deliberately NOT used for authorization: pinning a
    -- session to an IP breaks every mobile network.
    user_agent    TEXT,
    ip            INET,

    CONSTRAINT ck_auth_sessions_expiry CHECK (expires_at > created_at)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_auth_sessions_token ON auth_sessions (token_hash);
CREATE INDEX IF NOT EXISTS ix_auth_sessions_user       ON auth_sessions (user_id);
-- Partial: the sweeper only ever asks for rows that have already expired, and
-- that set is tiny compared to the table.
CREATE INDEX IF NOT EXISTS ix_auth_sessions_expires    ON auth_sessions (expires_at);


-- -----------------------------------------------------------------------------
--  auth_oauth_states
-- -----------------------------------------------------------------------------
-- One-time, short-lived state records for OAuth CSRF protection. The browser
-- receives only the raw random value in an HttpOnly cookie; PostgreSQL retains
-- only its SHA-256 hash and consumes it atomically on callback.
CREATE TABLE IF NOT EXISTS auth_oauth_states (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    state_hash  CHAR(64)    NOT NULL UNIQUE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    CONSTRAINT ck_auth_oauth_states_expiry CHECK (expires_at > created_at)
);
CREATE INDEX IF NOT EXISTS ix_auth_oauth_states_expires
    ON auth_oauth_states (expires_at);


-- -----------------------------------------------------------------------------
--  auth_tokens — email verification and password reset
-- -----------------------------------------------------------------------------
--  One table for both, distinguished by `purpose`. They have identical
--  lifecycles (issue, expire, redeem once) and splitting them would duplicate
--  every query for no gain.
--
--  Hashed for the same reason session tokens are: these arrive in a URL, and
--  URLs end up in logs, browser history and chat messages.
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auth_tokens (
    id          UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     UUID        NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     TEXT        NOT NULL,
    token_hash  CHAR(64)    NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    -- Non-null once redeemed. Single-use is enforced by checking this, not by
    -- deleting the row — an audit trail of "this reset was used at T" is worth
    -- more than the handful of bytes it costs.
    used_at     TIMESTAMPTZ,

    CONSTRAINT ck_auth_tokens_purpose CHECK (purpose IN ('email_verify', 'password_reset')),
    CONSTRAINT ck_auth_tokens_expiry  CHECK (expires_at > created_at)
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_auth_tokens_hash ON auth_tokens (token_hash);
CREATE INDEX IF NOT EXISTS ix_auth_tokens_user_purpose ON auth_tokens (user_id, purpose);


-- -----------------------------------------------------------------------------
--  updated_at
-- -----------------------------------------------------------------------------
--  In a trigger rather than in application code so it is true no matter who
--  writes the row — the API, a migration, or a person at a psql prompt.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS users_set_updated_at ON users;
CREATE TRIGGER users_set_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW
    EXECUTE FUNCTION set_updated_at();

COMMIT;

-- =============================================================================
--  FOLLOW-UP, NOT DONE HERE
--
--  Linking explorations to accounts:
--
--      ALTER TABLE sessions ADD COLUMN owner_id UUID REFERENCES users(id);
--
--  A new nullable column, not a conversion of the existing user_id, so rows
--  created before accounts existed keep working and become claimable rather
--  than orphaned. Deliberately left until the product decides what happens to
--  anonymous explorations when someone signs up.
-- =============================================================================
