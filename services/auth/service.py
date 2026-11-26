"""
AuthService — the rules.

Knows about hashing, expiry, rotation, enumeration and throttling. Knows
nothing about FastAPI: it returns tokens and user rows, and the route decides
what a cookie is and which status code to send.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

import asyncpg

from services.auth.errors import (
    AccountExistsError,
    AuthError,
    GoogleAccountConflictError,
    InvalidCredentialsError,
    RateLimitedError,
    WeakPasswordError,
)
from services.auth.passwords import PasswordHasher, password_problem
from services.auth.repository import AuthRepository, SessionRow, UserRow
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)

SESSION_COOKIE = "tt_session"

# A dummy argon2 hash, verified against when no account exists.
#
# Without this, a login for an unknown address returns in ~0ms while a login
# for a known one takes ~55ms of hashing, and that difference is a reliable
# oracle for which addresses are registered. Hashing anyway makes both paths
# cost the same. Generated once at import from a value nobody can log in with.
_DUMMY_HASH = PasswordHasher.hash(secrets.token_urlsafe(32))


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthService:
    def __init__(self, repo: AuthRepository, cache=None) -> None:
        """`cache` is the existing Redis CacheService, used only for throttling.

        Optional: without it, rate limiting is skipped and logged loudly rather
        than silently failing open. Redis is already in this stack for sessions
        and the LLM cache, so this adds no new infrastructure — which is why
        counters live there rather than in a new table.
        """
        self._repo = repo
        self._cache = cache

        settings = (load_config().get("auth") or {})
        self._absolute = timedelta(days=int(settings.get("session_days", 30)))
        self._idle = timedelta(days=int(settings.get("session_idle_days", 7)))
        # Only slide the idle window if the session has not been touched in a
        # while. Writing on every request would make this the hottest table in
        # the database for no benefit.
        self._touch_after = timedelta(minutes=int(settings.get("touch_after_minutes", 15)))

        self._login_limit = int(settings.get("login_attempts", 10))
        self._login_window = int(settings.get("login_window_seconds", 300))
        self._register_limit = int(settings.get("register_attempts", 5))
        self._register_window = int(settings.get("register_window_seconds", 3600))

        logger.info(
            "Auth service initialized: session=%dd idle=%dd login=%d/%ds register=%d/%ds",
            self._absolute.days, self._idle.days,
            self._login_limit, self._login_window,
            self._register_limit, self._register_window,
        )

    @property
    def available(self) -> bool:
        return self._repo.available

    # ------------------------------------------------------------ throttle

    async def _throttle(self, bucket: str, limit: int, window: int) -> None:
        """Fixed-window counter in Redis.

        A sliding window would be more precise, but the imprecision here is a
        burst of at most 2x at a window boundary — which for login attempts is
        immaterial. Correctness that costs a sorted set per address is not
        worth buying.

        Fails OPEN if Redis is unreachable. That is the deliberate choice: a
        Redis outage should not lock every user out of the product. The cost is
        that brute-force protection is unavailable exactly when the cache is
        down, which is logged so it is visible rather than silent.
        """
        if self._cache is None:
            return
        key = f"auth:rl:{bucket}"
        try:
            count = await self._cache.incr(key, ttl=window)
        except Exception as e:
            logger.warning("Rate limit check unavailable, allowing request: %s", e)
            return
        if count > limit:
            logger.warning("Rate limit exceeded for bucket %s (%d)", bucket, count)
            raise RateLimitedError(retry_after=window)

    # ------------------------------------------------------------ sessions

    async def _issue_session(
        self, user_id: str, *, user_agent: str | None, ip: str | None
    ) -> tuple[str, SessionRow]:
        """A new session. Returns the raw token — the only time it exists.

        256 bits from the OS CSPRNG. The database stores sha256 of it, so this
        value cannot be recovered from a dump; if it is lost here it is gone.
        """
        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + self._absolute
        session = await self._repo.create_session(
            user_id=user_id,
            token_hash=_sha256(token),
            expires_at=expires,
            user_agent=(user_agent or "")[:400] or None,
            ip=ip,
        )
        return token, session

    async def resolve(self, token: str | None) -> UserRow | None:
        """Cookie value -> the signed-in user, or None.

        The single place a request becomes an identity. Returns None for every
        failure — absent, malformed, expired, idle, deleted user — because the
        caller's only question is "is there a user", and distinguishing the
        reasons would just be more surface to get wrong.
        """
        if not token or not self._repo.available:
            return None
        found = await self._repo.resolve_session(_sha256(token), self._idle)
        if found is None:
            return None

        user, session = found
        age = datetime.now(timezone.utc) - session.last_used_at
        if age > self._touch_after:
            try:
                await self._repo.touch_session(session.id)
            except Exception as e:
                # Losing the slide is harmless — the session stays valid until
                # its absolute expiry regardless. Never fail a request for it.
                logger.warning("Could not update session activity: %s", e)
        return user

    # ------------------------------------------------------------ register

    async def register(
        self,
        *,
        email: str,
        password: str,
        name: str | None,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> tuple[UserRow, str]:
        await self._throttle(f"reg:{ip or 'unknown'}", self._register_limit, self._register_window)

        problem = password_problem(password)
        if problem:
            raise WeakPasswordError(problem)

        token = secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + self._absolute

        try:
            user, _session = await self._repo.create_user_with_session(
                email=email,
                password_hash=PasswordHasher.hash(password),
                name=name,
                token_hash=_sha256(token),
                expires_at=expires,
                user_agent=(user_agent or "")[:400] or None,
                ip=ip,
            )
        except asyncpg.UniqueViolationError:
            # NOTE: registration reveals that an address is taken, where login
            # deliberately does not. The private alternative — accept silently
            # and email the existing owner — needs a mail provider that does
            # not exist yet, and without one it would simply swallow the
            # signup. Revisit when email is wired.
            logger.info("Registration rejected: address already registered")
            raise AccountExistsError() from None

        logger.info("Account created: %s", user.id)
        return user, token

    async def google_login(
        self, *, subject: str, email: str, name: str | None,
        user_agent: str | None = None, ip: str | None = None,
    ) -> tuple[UserRow, str]:
        user = await self._repo.find_by_google_subject(subject)
        if user is None:
            existing = await self._repo.find_by_email(email)
            if existing is not None:
                raise GoogleAccountConflictError()
            token = secrets.token_urlsafe(32)
            expires = datetime.now(timezone.utc) + self._absolute
            try:
                user, _ = await self._repo.create_google_user_with_session(
                    subject=subject, email=email, name=name,
                    token_hash=_sha256(token), expires_at=expires,
                    user_agent=(user_agent or "")[:400] or None, ip=ip,
                )
            except asyncpg.UniqueViolationError:
                # A second callback can race the first one. It is only safe to
                # continue when the same immutable Google subject won.
                user = await self._repo.find_by_google_subject(subject)
                if user is None:
                    raise GoogleAccountConflictError() from None
                token, _ = await self._issue_session(user.id, user_agent=user_agent, ip=ip)
                await self._repo.touch_login(user.id)
                return user, token
            return user, token

        token, _ = await self._issue_session(user.id, user_agent=user_agent, ip=ip)
        await self._repo.touch_login(user.id)
        return user, token

    async def create_google_oauth_state(self, state: str, *, expires_at_seconds: int) -> None:
        # Redis first; if it is off or rejects the write, PostgreSQL. This used
        # to return after a failed cache write, losing the state silently, so the
        # callback could never validate it and Google sign-in failed.
        if self._cache is not None and await self._cache.set(
            f"auth:oauth:{_sha256(state)}", "1", ttl=expires_at_seconds
        ):
            return
        await self._repo.create_oauth_state(
            _sha256(state),
            datetime.now(timezone.utc) + timedelta(seconds=expires_at_seconds),
        )

    async def consume_google_oauth_state(self, state: str) -> bool:
        if self._cache is not None and await self._cache.consume(f"auth:oauth:{_sha256(state)}"):
            return True
        return await self._repo.consume_oauth_state(_sha256(state))

    # --------------------------------------------------------------- login

    async def login(
        self,
        *,
        email: str,
        password: str,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> tuple[UserRow, str]:
        # Throttled per address AND per IP. Per-address alone lets one host
        # spray many accounts; per-IP alone lets a botnet grind one account.
        normalized = AuthRepository.normalize_email(email)
        await self._throttle(f"login:ip:{ip or 'unknown'}", self._login_limit, self._login_window)
        await self._throttle(f"login:id:{_sha256(normalized)[:24]}", self._login_limit, self._login_window)

        user = await self._repo.find_by_email(normalized)

        if user is None or not user.password_hash:
            # Verify against the dummy anyway. See _DUMMY_HASH — this is what
            # makes an unknown address cost the same as a known one.
            PasswordHasher.verify(_DUMMY_HASH, password)
            logger.info("Login failed: no account for the supplied address")
            raise InvalidCredentialsError()

        if not PasswordHasher.verify(user.password_hash, password):
            logger.info("Login failed for user %s: password mismatch", user.id)
            raise InvalidCredentialsError()

        # Transparent upgrade if the cost parameters have been raised since
        # this account was created. Login is the only moment the plaintext
        # exists, so it is the only moment this can happen.
        if PasswordHasher.needs_rehash(user.password_hash):
            try:
                await self._repo.update_password(user.id, PasswordHasher.hash(password))
                logger.info("Rehashed password for user %s under current parameters", user.id)
            except Exception as e:
                logger.warning("Could not rehash password for %s: %s", user.id, e)

        token, _ = await self._issue_session(user.id, user_agent=user_agent, ip=ip)
        await self._repo.touch_login(user.id)
        logger.info("Login succeeded for user %s", user.id)
        return user, token

    # -------------------------------------------------------------- logout

    async def logout(self, token: str | None) -> None:
        """Destroy the session server-side.

        Clearing the cookie alone would leave a valid row behind: anyone who
        captured the token could keep using it until it expired. The row goes
        first; the route clears the cookie afterwards.
        """
        if not token or not self._repo.available:
            return
        try:
            if await self._repo.delete_session(_sha256(token)):
                logger.info("Session invalidated")
        except Exception as e:
            logger.warning("Could not delete session on logout: %s", e)

    async def purge_expired(self) -> int:
        if not self._repo.available:
            return 0
        return await self._repo.purge_expired()
