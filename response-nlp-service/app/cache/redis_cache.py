"""Redis cache. Strictly an accelerator.

THE RULE: PostgreSQL is the source of truth, and Redis being down must be
invisible to correctness. Every method here therefore swallows its own errors
and behaves as a miss — a cache that can raise is a cache that turns a
performance dependency into an availability one.

Nothing is ever read from here that is not also derivable from PostgreSQL, and
nothing is written here that PostgreSQL does not already hold.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics import cache_errors, cache_hits, cache_misses

logger = get_logger(__name__)

CONCEPTS_KEY = "concepts:{generation_id}"
PROCESSING_KEY = "processing:{generation_id}"

DEFAULT_TTL_SECONDS = 3600


class RedisCache:
    """Async Redis wrapper that never raises.

    A short socket timeout is deliberate: an unresponsive Redis must fail fast
    into a miss rather than adding its timeout to every request. Waiting on a
    cache is strictly worse than not having one.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        ttl: int = DEFAULT_TTL_SECONDS,
        socket_timeout: float = 0.25,
    ) -> None:
        self.url = url or str(settings.redis_url)
        self.ttl = ttl
        self.socket_timeout = socket_timeout
        self._client: Any = None
        self._unavailable = False

    async def _get_client(self) -> Any:
        if self._unavailable:
            return None
        if self._client is None:
            try:
                from redis.asyncio import Redis

                self._client = Redis.from_url(
                    self.url,
                    socket_timeout=self.socket_timeout,
                    socket_connect_timeout=self.socket_timeout,
                    decode_responses=True,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("redis unavailable", extra={"error": str(exc)})
                self._unavailable = True
                return None
        return self._client

    async def ping(self) -> bool:
        client = await self._get_client()
        if client is None:
            return False
        try:
            return bool(await client.ping())
        except Exception:  # noqa: BLE001
            # Deliberately silent. This is a probe called on every readiness
            # check; logging each failure would flood the log for the entire
            # duration of a Redis outage while adding nothing — the outage is
            # already visible as `redis: false` in /health/ready.
            return False

    async def get(self, key: str) -> Any | None:
        client = await self._get_client()
        if client is None:
            cache_misses.inc()
            return None
        try:
            raw = await client.get(key)
        except Exception as exc:  # noqa: BLE001 - degrade, never propagate
            cache_errors.inc()
            logger.debug("cache get failed", extra={"key": key, "error": str(exc)})
            return None

        if raw is None:
            cache_misses.inc()
            return None

        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            # A corrupt entry is a miss, not an error. Deleting it stops the
            # same bad value being re-read forever.
            cache_errors.inc()
            await self.delete(key)
            return None

        cache_hits.inc()
        return value

    async def set(self, key: str, value: Any, ttl: int | None = None) -> bool:
        client = await self._get_client()
        if client is None:
            return False
        try:
            await client.set(key, json.dumps(value, default=str), ex=ttl or self.ttl)
            return True
        except Exception as exc:  # noqa: BLE001
            cache_errors.inc()
            logger.debug("cache set failed", extra={"key": key, "error": str(exc)})
            return False

    async def delete(self, *keys: str) -> int:
        client = await self._get_client()
        if client is None or not keys:
            return 0
        try:
            return int(await client.delete(*keys))
        except Exception as exc:  # noqa: BLE001
            cache_errors.inc()
            logger.debug("cache delete failed", extra={"error": str(exc)})
            return 0

    # --- domain helpers --------------------------------------------------

    async def get_concepts(self, generation_id: uuid.UUID) -> list[dict] | None:
        return await self.get(CONCEPTS_KEY.format(generation_id=generation_id))

    async def set_concepts(
        self, generation_id: uuid.UUID, concepts: list[dict]
    ) -> bool:
        return await self.set(
            CONCEPTS_KEY.format(generation_id=generation_id), concepts
        )

    async def get_processing(self, generation_id: uuid.UUID) -> dict | None:
        return await self.get(PROCESSING_KEY.format(generation_id=generation_id))

    async def set_processing(self, generation_id: uuid.UUID, state: dict) -> bool:
        # Shorter TTL than concepts: status is mutable and a stale value is
        # more misleading than a missing one.
        return await self.set(
            PROCESSING_KEY.format(generation_id=generation_id), state, ttl=60
        )

    async def invalidate_generation(self, generation_id: uuid.UUID) -> int:
        """Drop both keys.

        Called after every write, so a reprocess cannot be masked by a stale
        entry. Invalidation is on the write path precisely because a cache that
        only expires by TTL will serve wrong data for the length of that TTL.
        """
        return await self.delete(
            CONCEPTS_KEY.format(generation_id=generation_id),
            PROCESSING_KEY.format(generation_id=generation_id),
        )

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:  # noqa: BLE001
                pass
            self._client = None


_cache: RedisCache | None = None


def get_cache() -> RedisCache:
    global _cache
    if _cache is None:
        _cache = RedisCache()
    return _cache


async def close_cache() -> None:
    global _cache
    if _cache is not None:
        await _cache.close()
        _cache = None
