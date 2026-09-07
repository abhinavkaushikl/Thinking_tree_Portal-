"""
Authentication tests.

Runs against a REAL PostgreSQL and a real FastAPI app — no mocked database and
no fake session layer. An auth test suite that stubs the store proves the stubs
work; the properties that matter here (uniqueness, atomicity, the hash never
leaving the process, the token never leaving as plaintext) are all properties
of the database and the wire, and only appear when both are real.

    pytest tests/test_auth.py -v

Every user is created under a unique address and removed afterwards, so the
suite is safe to run against a development database repeatedly.
"""

from __future__ import annotations

import os
import re
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from api.app import create_app
from api.dependencies import init_services, shutdown_services
from services.auth.passwords import PasswordHasher, password_problem

GOOD_PASSWORD = "a-long-enough-passphrase"


# NOT a .test / .example / .invalid domain: those are RFC-2606 reserved and
# email-validator rejects them outright — correctly, since nobody should be
# able to register one. Fixtures need an address the real validator accepts.
TEST_DOMAIN = "thinktree-fixtures.dev"


def unique_email() -> str:
    return f"test-{uuid.uuid4().hex[:16]}@{TEST_DOMAIN}"


# loop_scope="module" is load-bearing. The asyncpg pool created here binds to
# whichever event loop is running; without it pytest-asyncio gives each test a
# fresh loop and every query fails with "attached to a different loop".
@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def app():
    await init_services()
    yield create_app()
    await shutdown_services()


@pytest_asyncio.fixture(loop_scope="module")
async def client(app):
    # ASGITransport talks to the app in-process: real routing, real
    # dependencies, real database, no socket.
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as c:
        yield c


@pytest_asyncio.fixture(autouse=True, loop_scope="module")
async def clear_rate_limits():
    """Reset the limiter between tests.

    Every request here arrives from the same client, so without this the tenth
    login in the whole file starts returning 429 and fails assertions that have
    nothing to do with rate limiting. The limiter gets its own test below,
    where the counting is the point.
    """
    try:
        from api.dependencies import get_cache
        cache = get_cache()
        if cache is not None:
            keys = [k async for k in cache._redis.scan_iter("auth:rl:*")]
            if keys:
                await cache._redis.delete(*keys)
    except Exception:
        pass
    yield


@pytest_asyncio.fixture(loop_scope="module")
async def pool():
    from api.dependencies import _pg_pool
    if _pg_pool is None:
        pytest.skip("PostgreSQL unavailable")
    return _pg_pool


# ---------------------------------------------------------------- passwords


class TestPasswordHashing:
    def test_hash_is_argon2id(self):
        assert PasswordHasher.hash(GOOD_PASSWORD).startswith("$argon2id$")

    def test_same_password_hashes_differently(self):
        """Distinct salts. Identical hashes would leak which users share one."""
        assert PasswordHasher.hash(GOOD_PASSWORD) != PasswordHasher.hash(GOOD_PASSWORD)

    def test_verify_roundtrip(self):
        h = PasswordHasher.hash(GOOD_PASSWORD)
        assert PasswordHasher.verify(h, GOOD_PASSWORD)
        assert not PasswordHasher.verify(h, GOOD_PASSWORD + "x")

    def test_malformed_hash_fails_closed(self):
        assert not PasswordHasher.verify("not-a-hash", GOOD_PASSWORD)

    def test_long_password_is_rejected_not_truncated(self):
        """Truncating would make a password weaker than the user believes."""
        assert password_problem("x" * 2000) is not None

    @pytest.mark.parametrize("weak", ["short", "password", "12345678", "admin123"])
    def test_weak_passwords_rejected(self, weak):
        assert password_problem(weak) is not None

    def test_reasonable_password_accepted(self):
        assert password_problem(GOOD_PASSWORD) is None


# ------------------------------------------------------------- registration


@pytest.mark.asyncio(loop_scope="module")
class TestRegistration:
    async def test_creates_account_and_signs_in(self, client, pool):
        email = unique_email()
        r = await client.post(
            "/api/auth/register",
            json={"email": email, "password": GOOD_PASSWORD, "name": "Test"},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["user"]["email"] == email
        assert body["user"]["emailVerified"] is False
        # Registration signs you in, so a session cookie must come back.
        assert "tt_session" in r.cookies

        row = await pool.fetchrow("SELECT * FROM users WHERE email = $1", email)
        assert row is not None
        await pool.execute("DELETE FROM users WHERE email = $1", email)

    async def test_password_is_never_stored_in_plaintext(self, client, pool):
        email = unique_email()
        await client.post(
            "/api/auth/register", json={"email": email, "password": GOOD_PASSWORD}
        )
        stored = await pool.fetchval("SELECT password_hash FROM users WHERE email=$1", email)
        assert GOOD_PASSWORD not in stored
        assert stored.startswith("$argon2id$")
        await pool.execute("DELETE FROM users WHERE email = $1", email)

    async def test_email_is_normalised(self, client, pool):
        """Stored lowercase, so the unique index is meaningful."""
        email = unique_email()
        await client.post(
            "/api/auth/register",
            json={"email": email.upper(), "password": GOOD_PASSWORD},
        )
        stored = await pool.fetchval("SELECT email FROM users WHERE lower(email)=$1", email)
        assert stored == email.lower()
        await pool.execute("DELETE FROM users WHERE lower(email) = $1", email)

    async def test_duplicate_email_rejected_case_insensitively(self, client, pool):
        email = unique_email()
        first = await client.post(
            "/api/auth/register", json={"email": email, "password": GOOD_PASSWORD}
        )
        assert first.status_code == 201
        again = await client.post(
            "/api/auth/register",
            json={"email": email.upper(), "password": GOOD_PASSWORD},
        )
        assert again.status_code == 409
        # The message must not carry the database's words.
        assert "duplicate" not in again.text.lower()
        assert "constraint" not in again.text.lower()
        await pool.execute("DELETE FROM users WHERE lower(email) = $1", email)

    async def test_invalid_email_rejected(self, client):
        r = await client.post(
            "/api/auth/register",
            json={"email": "not-an-email", "password": GOOD_PASSWORD},
        )
        assert r.status_code == 422

    async def test_weak_password_rejected(self, client):
        r = await client.post(
            "/api/auth/register", json={"email": unique_email(), "password": "short"}
        )
        assert r.status_code == 422

    async def test_missing_fields_rejected(self, client):
        assert (await client.post("/api/auth/register", json={})).status_code == 422

    async def test_unexpected_fields_rejected(self, client):
        r = await client.post(
            "/api/auth/register",
            json={
                "email": unique_email(),
                "password": GOOD_PASSWORD,
                "is_admin": True,
            },
        )
        assert r.status_code == 422, "extra=forbid must reject mass assignment"


# -------------------------------------------------------------------- login


@pytest_asyncio.fixture(loop_scope="module")
async def account(client, pool):
    """A registered user, cleaned up afterwards."""
    email = unique_email()
    await client.post(
        "/api/auth/register", json={"email": email, "password": GOOD_PASSWORD}
    )
    # Drop the cookie registration left behind, so each test signs in explicitly.
    client.cookies.clear()
    yield email
    await pool.execute("DELETE FROM users WHERE lower(email) = $1", email)


@pytest.mark.asyncio(loop_scope="module")
class TestLogin:
    async def test_correct_credentials(self, client, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        assert r.status_code == 200
        assert r.json()["user"]["email"] == account
        assert "tt_session" in r.cookies

    async def test_wrong_password_rejected(self, client, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": "wrong-password-x"}
        )
        assert r.status_code == 401

    async def test_unknown_email_and_wrong_password_are_indistinguishable(
        self, client, account
    ):
        """The anti-enumeration property, stated as a test."""
        unknown = await client.post(
            "/api/auth/login",
            json={"email": unique_email(), "password": GOOD_PASSWORD},
        )
        wrong = await client.post(
            "/api/auth/login", json={"email": account, "password": "wrong-password-x"}
        )
        assert unknown.status_code == wrong.status_code == 401
        assert unknown.json() == wrong.json()

    async def test_malformed_request_rejected(self, client):
        assert (await client.post("/api/auth/login", json={"email": "a"})).status_code == 422

    @pytest.mark.parametrize(
        "payload",
        ["' OR 1=1 --", "'; DROP TABLE users; --", "admin'--", "\\'; SELECT 1; --"],
    )
    async def test_sql_injection_is_inert(self, client, pool, payload):
        r = await client.post(
            "/api/auth/login", json={"email": payload, "password": payload}
        )
        assert r.status_code in (401, 422)
        # The table is still there, which is the actual assertion.
        assert await pool.fetchval("SELECT to_regclass('public.users')") is not None


# ------------------------------------------------------------------ session


@pytest.mark.asyncio(loop_scope="module")
class TestSession:
    async def test_me_is_null_when_signed_out(self, client):
        client.cookies.clear()
        r = await client.get("/api/auth/me")
        assert r.status_code == 200
        assert r.json()["user"] is None

    async def test_session_survives_across_requests(self, client, account):
        await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        # Same client, new request — this is what a page refresh looks like.
        r = await client.get("/api/auth/me")
        assert r.json()["user"]["email"] == account

    async def test_cookie_is_httponly_and_samesite(self, client, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        header = r.headers.get("set-cookie", "")
        assert "HttpOnly" in header, "JS must not be able to read the session"
        assert "samesite=lax" in header.lower()
        assert "Path=/" in header

    async def test_token_is_stored_hashed_not_raw(self, client, pool, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        raw = r.cookies["tt_session"]
        found = await pool.fetchval(
            "SELECT count(*) FROM auth_sessions WHERE token_hash = $1", raw
        )
        assert found == 0, "the raw token must never appear in the database"

    async def test_login_rotates_the_session(self, client, account):
        a = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        b = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        assert a.cookies["tt_session"] != b.cookies["tt_session"]

    async def test_logout_invalidates_server_side(self, client, pool, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        token = r.cookies["tt_session"]

        await client.post("/api/auth/logout")
        assert (await client.get("/api/auth/me")).json()["user"] is None

        # And the captured cookie is dead too — not merely cleared in this
        # browser. This is the difference between logout and forgetting.
        replay = await client.get("/api/auth/me", cookies={"tt_session": token})
        assert replay.json()["user"] is None

    async def test_invalid_session_token_is_rejected(self, client):
        r = await client.get("/api/auth/me", cookies={"tt_session": "not-a-real-token"})
        assert r.json()["user"] is None

    async def test_expired_session_is_rejected(self, client, pool, account):
        r = await client.post(
            "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
        )
        assert r.json()["user"] is not None
        # Age the row past its absolute expiry rather than waiting 30 days.
        # BOTH timestamps move: ck_auth_sessions_expiry enforces
        # expires_at > created_at, so backdating only the expiry is rejected by
        # the database — which is the constraint working, and worth keeping.
        await pool.execute(
            """
            UPDATE auth_sessions
               SET created_at = now() - interval '2 hours',
                   expires_at = now() - interval '1 hour'
             WHERE user_id = (SELECT id FROM users WHERE lower(email) = $1)
            """,
            account,
        )
        assert (await client.get("/api/auth/me")).json()["user"] is None


# ----------------------------------------------------------------- leakage


@pytest.mark.asyncio(loop_scope="module")
class TestNoLeakage:
    async def test_no_secret_ever_appears_in_a_response(self, client, account):
        """One assertion over every auth response, because a leak added later
        is far more likely than one written today."""
        forbidden = re.compile(
            r"password_hash|\$argon2|token_hash|session_token|"
            r"psycopg|asyncpg|Traceback|SELECT |INSERT |relation \"",
            re.IGNORECASE,
        )
        responses = [
            await client.post(
                "/api/auth/login", json={"email": account, "password": GOOD_PASSWORD}
            ),
            await client.get("/api/auth/me"),
            await client.post(
                "/api/auth/login", json={"email": account, "password": "wrong-x"}
            ),
            await client.post(
                "/api/auth/register",
                json={"email": account, "password": GOOD_PASSWORD},
            ),
            await client.post("/api/auth/logout"),
        ]
        for r in responses:
            assert not forbidden.search(r.text), f"leak in {r.request.url}: {r.text[:200]}"

    async def test_public_user_model_cannot_carry_a_hash(self):
        from models.schemas import PublicUser
        fields = set(PublicUser.model_fields)
        assert fields == {"id", "email", "name", "emailVerified"}


@pytest.mark.asyncio(loop_scope="module")
class TestRateLimiting:
    async def test_repeated_failures_are_throttled(self, client):
        """Brute force protection, counted in Redis.

        Asserts the transition rather than an exact count: the limit is
        configuration, and pinning the test to today's number would make a
        config change look like a regression.
        """
        codes = []
        for _ in range(14):
            r = await client.post(
                "/api/auth/login",
                json={"email": unique_email(), "password": "wrong-password-here"},
            )
            codes.append(r.status_code)

        assert 401 in codes, "some attempts must be allowed through"
        assert 429 in codes, "sustained failures must eventually be throttled"
        # And once it trips it stays tripped for the window.
        assert codes[-1] == 429
        assert codes.index(429) > 0, "the very first attempt must not be blocked"
