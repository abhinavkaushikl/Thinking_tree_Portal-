"""
Auth persistence.

The only module in the system that writes SQL against users, auth_sessions and
auth_tokens. It knows nothing about hashing, expiry policy or HTTP — it stores
what it is given and returns what it finds.

Every statement is parameterized with asyncpg's $n placeholders. There is no
string interpolation of user input anywhere in this file, and there should
never be: asyncpg sends parameters out of band, so a value can never be parsed
as SQL regardless of what it contains.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import asyncpg

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class UserRow:
    id: str
    email: str
    name: str | None
    email_verified: bool
    created_at: datetime
    last_login_at: datetime | None
    # Present only on the read path that authenticates. Never serialised — see
    # the API schemas, which have no field capable of carrying it.
    password_hash: str | None = None

    def public(self) -> dict:
        """The shape the client may see. Whitelist, not blacklist.

        Built by naming the safe fields rather than by deleting the unsafe
        ones, so a column added later is private by default instead of leaking
        the moment someone forgets to exclude it.
        """
        return {
            "id": self.id,
            "email": self.email,
            "name": self.name,
            "emailVerified": self.email_verified,
        }


@dataclass(frozen=True)
class SessionRow:
    id: str
    user_id: str
    created_at: datetime
    last_used_at: datetime
    expires_at: datetime


class AuthRepository:
    def __init__(self, pool: asyncpg.Pool | None) -> None:
        self._pool = pool

    @property
    def available(self) -> bool:
        """False when PostgreSQL is unreachable.

        The rest of this API degrades gracefully without the database — courses
        still generate. Authentication cannot: there is nowhere to check a
        password. Callers use this to return a clean 503 rather than a stack
        trace from a None pool.
        """
        return self._pool is not None

    # ---------------------------------------------------------------- users

    @staticmethod
    def normalize_email(email: str) -> str:
        """Trim and lowercase. Applied on every read AND every write.

        Doing it in one place is what makes the unique index meaningful —
        normalising only on insert would let a lookup for 'A@b.com' miss the
        row stored as 'a@b.com'.
        """
        return email.strip().lower()

    async def find_by_email(self, email: str) -> UserRow | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, email, name, email_verified, created_at,
                   last_login_at, password_hash
            FROM users
            WHERE lower(email) = $1
            """,
            self.normalize_email(email),
        )
        return self._to_user(row, with_hash=True) if row else None

    async def find_by_google_subject(self, subject: str) -> UserRow | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, email, name, email_verified, created_at,
                   last_login_at, password_hash
            FROM users WHERE google_subject = $1
            """,
            subject,
        )
        return self._to_user(row, with_hash=True) if row else None

    async def find_by_id(self, user_id: str) -> UserRow | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, email, name, email_verified, created_at, last_login_at
            FROM users
            WHERE id = $1
            """,
            user_id,
        )
        return self._to_user(row) if row else None

    async def create_user_with_session(
        self,
        *,
        email: str,
        password_hash: str,
        name: str | None,
        token_hash: str,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
    ) -> tuple[UserRow, SessionRow]:
        """Register and sign in, atomically.

        One transaction on purpose. A user created without their session is an
        account whose owner was told registration failed and who therefore
        cannot get back into it without a password reset; a session created
        without its user cannot exist at all. Either both rows land or neither
        does.
        """
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                try:
                    user = await conn.fetchrow(
                        """
                        INSERT INTO users (email, password_hash, name)
                        VALUES ($1, $2, $3)
                        RETURNING id, email, name, email_verified,
                                  created_at, last_login_at
                        """,
                        self.normalize_email(email),
                        password_hash,
                        (name or "").strip() or None,
                    )
                except asyncpg.UniqueViolationError:
                    # Re-raised as itself; the service turns it into the public
                    # AccountExistsError. The database message never leaves here.
                    raise

                session = await conn.fetchrow(
                    """
                    INSERT INTO auth_sessions
                        (user_id, token_hash, expires_at, user_agent, ip)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING id, user_id, created_at, last_used_at, expires_at
                    """,
                    user["id"], token_hash, expires_at, user_agent, ip,
                )

        return self._to_user(user), self._to_session(session)

    async def create_google_user_with_session(
        self, *, subject: str, email: str, name: str | None,
        token_hash: str, expires_at: datetime,
        user_agent: str | None, ip: str | None,
    ) -> tuple[UserRow, SessionRow]:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                user = await conn.fetchrow(
                    """
                    INSERT INTO users
                        (email, password_hash, google_subject, name, email_verified)
                    VALUES ($1, NULL, $2, $3, TRUE)
                    RETURNING id, email, name, email_verified, created_at, last_login_at
                    """,
                    self.normalize_email(email), subject, (name or "").strip() or None,
                )
                session = await conn.fetchrow(
                    """
                    INSERT INTO auth_sessions
                        (user_id, token_hash, expires_at, user_agent, ip)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING id, user_id, created_at, last_used_at, expires_at
                    """,
                    user["id"], token_hash, expires_at, user_agent, ip,
                )
        return self._to_user(user), self._to_session(session)

    # ---------------------------------------------------------- OAuth state

    async def create_oauth_state(self, state_hash: str, expires_at: datetime) -> None:
        await self._pool.execute(
            "INSERT INTO auth_oauth_states (state_hash, expires_at) VALUES ($1, $2)",
            state_hash,
            expires_at,
        )

    async def consume_oauth_state(self, state_hash: str) -> bool:
        row = await self._pool.fetchrow(
            """
            DELETE FROM auth_oauth_states
            WHERE state_hash = $1 AND expires_at > now()
            RETURNING id
            """,
            state_hash,
        )
        return row is not None

    async def touch_login(self, user_id: str) -> None:
        await self._pool.execute(
            "UPDATE users SET last_login_at = now() WHERE id = $1", user_id
        )

    async def update_password(self, user_id: str, password_hash: str) -> None:
        await self._pool.execute(
            "UPDATE users SET password_hash = $2 WHERE id = $1",
            user_id, password_hash,
        )

    # ------------------------------------------------------------- sessions

    async def create_session(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
        user_agent: str | None,
        ip: str | None,
    ) -> SessionRow:
        row = await self._pool.fetchrow(
            """
            INSERT INTO auth_sessions (user_id, token_hash, expires_at, user_agent, ip)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id, user_id, created_at, last_used_at, expires_at
            """,
            user_id, token_hash, expires_at, user_agent, ip,
        )
        return self._to_session(row)

    async def resolve_session(
        self, token_hash: str, idle_timeout: timedelta
    ) -> tuple[UserRow, SessionRow] | None:
        """Token hash -> the user, if the session is still good.

        Both expiries are checked in SQL rather than in Python: an expired row
        must never be returned even briefly, and doing the comparison against
        the database's own now() avoids trusting the application server's clock.
        """
        row = await self._pool.fetchrow(
            """
            SELECT s.id            AS session_id,
                   s.user_id,
                   s.created_at    AS session_created,
                   s.last_used_at,
                   s.expires_at,
                   u.id, u.email, u.name, u.email_verified,
                   u.created_at, u.last_login_at
            FROM auth_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = $1
              AND s.expires_at > now()
              AND s.last_used_at > now() - $2::interval
            """,
            token_hash, idle_timeout,
        )
        if row is None:
            return None

        user = UserRow(
            id=str(row["id"]),
            email=row["email"],
            name=row["name"],
            email_verified=row["email_verified"],
            created_at=row["created_at"],
            last_login_at=row["last_login_at"],
        )
        session = SessionRow(
            id=str(row["session_id"]),
            user_id=str(row["user_id"]),
            created_at=row["session_created"],
            last_used_at=row["last_used_at"],
            expires_at=row["expires_at"],
        )
        return user, session

    async def touch_session(self, session_id: str) -> None:
        """Slide the idle window forward.

        Called on authenticated requests, not on every request — see the
        service, which throttles it. Writing a row on every single API call
        would make the session table the busiest thing in the database.
        """
        await self._pool.execute(
            "UPDATE auth_sessions SET last_used_at = now() WHERE id = $1", session_id
        )

    async def delete_session(self, token_hash: str) -> bool:
        result = await self._pool.execute(
            "DELETE FROM auth_sessions WHERE token_hash = $1", token_hash
        )
        return result.endswith(" 1")

    async def delete_sessions_for_user(self, user_id: str) -> int:
        """Every session, everywhere. Used after a password change.

        Anyone who knew the old password may be holding a live cookie, and
        changing the password has to end that — otherwise a compromised account
        stays compromised after the owner does the one thing they were told to.
        """
        result = await self._pool.execute(
            "DELETE FROM auth_sessions WHERE user_id = $1", user_id
        )
        return int(result.rsplit(" ", 1)[-1] or 0)

    async def purge_expired(self) -> int:
        result = await self._pool.execute(
            "DELETE FROM auth_sessions WHERE expires_at <= now()"
        )
        return int(result.rsplit(" ", 1)[-1] or 0)

    # ---------------------------------------------------------------- utils

    @staticmethod
    def _to_user(row, with_hash: bool = False) -> UserRow:
        return UserRow(
            id=str(row["id"]),
            email=row["email"],
            name=row["name"],
            email_verified=row["email_verified"],
            created_at=row["created_at"],
            last_login_at=row["last_login_at"],
            password_hash=row["password_hash"] if with_hash else None,
        )

    @staticmethod
    def _to_session(row) -> SessionRow:
        return SessionRow(
            id=str(row["id"]),
            user_id=str(row["user_id"]),
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
            expires_at=row["expires_at"],
        )
