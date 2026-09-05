"""Retry policy.

The whole value here is the *classification*, not the backoff loop. Retrying a
permanent failure is worse than not retrying at all: it multiplies cost and
latency, delays the error reaching a human, and on a rate limit actively makes
the outage deeper. So every exception is sorted into transient or permanent
first, and only transient ones are retried.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from sqlalchemy.exc import (
    DBAPIError,
    IntegrityError,
    InterfaceError,
    OperationalError,
    ProgrammingError,
)

from app.core.logging import get_logger
from app.llm.base import (
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
)

logger = get_logger(__name__)

T = TypeVar("T")

# Conditions that a later attempt can plausibly resolve.
TRANSIENT: tuple[type[Exception], ...] = (
    LLMTimeoutError,        # provider was slow
    LLMProviderError,       # transport, 5xx, rate limit
    TimeoutError,
    ConnectionError,
    OperationalError,       # PostgreSQL: connection lost, server restarting
    InterfaceError,         # connection already closed
)

# Conditions that will fail identically forever.
PERMANENT: tuple[type[Exception], ...] = (
    LLMResponseError,       # schema violation — same prompt, same failure
    IntegrityError,         # constraint violation — data, not timing
    ProgrammingError,       # bad SQL
    ValueError,
    TypeError,
    KeyError,
)

# Substrings that mark a rate limit. Matched on the message because providers
# surface 429s through a dozen different exception types, and the retry
# decision must not depend on which SDK raised it.
RATE_LIMIT_MARKERS = ("rate limit", "rate_limit", "429", "too many requests", "quota")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 30.0
    # Full jitter. Without it, N workers that failed on the same downstream
    # outage retry at the same instant and re-create the thundering herd that
    # caused it.
    jitter: bool = True

    def delay_for(self, attempt: int) -> float:
        raw = min(self.base_delay * (2 ** max(attempt - 1, 0)), self.max_delay)
        return random.uniform(0, raw) if self.jitter else raw


DEFAULT_POLICY = RetryPolicy()
# Rate limits deserve longer, calmer waits than a dropped connection.
RATE_LIMIT_POLICY = RetryPolicy(max_attempts=4, base_delay=2.0, max_delay=60.0)


def is_rate_limit(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in RATE_LIMIT_MARKERS)


def is_transient(exc: BaseException) -> bool:
    """Classify. Permanent wins on ties.

    IntegrityError subclasses DBAPIError, and OperationalError does too, so the
    permanent check must run first or a constraint violation would be retried
    forever.
    """
    if isinstance(exc, PERMANENT):
        return False
    if isinstance(exc, TRANSIENT):
        return True
    if isinstance(exc, DBAPIError):
        # connection_invalidated is SQLAlchemy telling us the pool already
        # discarded the connection — the retry gets a fresh one.
        return bool(getattr(exc, "connection_invalidated", False))
    return False


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy | None = None,
    name: str = "operation",
) -> T:
    """Run `operation`, retrying only transient failures.

    Re-raises the last exception when attempts run out, so the caller sees the
    real cause rather than a wrapper that hides it.
    """
    last: BaseException | None = None
    effective = policy or DEFAULT_POLICY

    for attempt in range(1, effective.max_attempts + 1):
        try:
            return await operation()
        except Exception as exc:
            last = exc

            if not is_transient(exc):
                logger.warning(
                    "permanent failure; not retrying",
                    extra={
                        "operation": name,
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                    },
                )
                raise

            active = RATE_LIMIT_POLICY if is_rate_limit(exc) else effective
            if attempt >= active.max_attempts:
                logger.error(
                    "transient failure; attempts exhausted",
                    extra={
                        "operation": name,
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                    },
                )
                raise

            delay = active.delay_for(attempt)
            logger.warning(
                "transient failure; retrying",
                extra={
                    "operation": name,
                    "attempt": attempt,
                    "retry_in": round(delay, 3),
                    "error_type": type(exc).__name__,
                    "rate_limited": is_rate_limit(exc),
                },
            )
            await asyncio.sleep(delay)

    assert last is not None
    raise last
