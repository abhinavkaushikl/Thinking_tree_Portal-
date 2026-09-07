"""
Authentication.

Accounts, passwords and sessions. Its own capability, in the same shape as
services/explanation: a repository that knows SQL, a service that knows rules,
and nothing in either that knows what HTTP is.

    api/routes/auth.py     HTTP: status codes, cookies, request shapes
        -> AuthService     rules: hashing, expiry, rotation, enumeration
        -> AuthRepository  SQL: parameterized, nothing else
        -> PostgreSQL
"""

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
from services.auth.service import AuthService, SESSION_COOKIE

__all__ = [
    "AuthError",
    "AuthRepository",
    "AuthService",
    "AccountExistsError",
    "GoogleAccountConflictError",
    "InvalidCredentialsError",
    "PasswordHasher",
    "RateLimitedError",
    "SESSION_COOKIE",
    "SessionRow",
    "UserRow",
    "WeakPasswordError",
    "password_problem",
]
