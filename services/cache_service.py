"""
Redis Cache Service.

WHY THIS EXISTS:
Without cache: every "teach me transformers" at beginner level
  = 3 LLM API calls = ~$0.003 + 3 seconds
With cache: second person asking the same thing
  = 0 LLM calls = $0 + ~1ms from Redis

HOW IT WORKS:
┌─────────┐     ┌─────────┐     ┌─────────┐
│ Request  │────►│  Redis  │────►│ Cache   │
│          │     │ GET key │     │ HIT?    │
└─────────┘     └─────────┘     └────┬────┘
                                     │
                              Yes ◄──┴──► No
                               │          │
                          Return it    Call LLM
                          (1ms)        Store result
                                       (3 sec)

Cache key = SHA256(system_prompt + user_prompt)
Same question = same key = instant response
"""

import os

import redis.asyncio as redis

from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)


class CacheService:
    def __init__(self) -> None:
        config = load_config()
        redis_url = os.getenv("REDIS_URL", "").strip() or config["redis"]["url"]
        try:
            self._redis: redis.Redis = redis.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=5,
                retry_on_timeout=True,
            )
            self._available = True
            logger.info("Cache service initialized: %s", redis_url)
        except Exception as e:
            logger.warning("Redis unavailable (%s), running without cache", e)
            self._redis = None
            self._available = False

    async def get(self, key: str) -> str | None:
        if not self._available:
            return None
        try:
            return await self._redis.get(key)
        except redis.RedisError as e:
            logger.warning("Redis GET failed for %s: %s", key[:20], e)
            return None

    async def set(self, key: str, value: str, ttl: int = 86400) -> None:
        if not self._available:
            return
        try:
            await self._redis.set(key, value, ex=ttl)
        except redis.RedisError as e:
            logger.warning("Redis SET failed for %s: %s", key[:20], e)

    async def consume(self, key: str) -> bool:
        """Read and delete a one-time value atomically."""
        if not self._available:
            return False
        try:
            return await self._redis.getdel(key) is not None
        except redis.RedisError as e:
            logger.warning("Redis GETDEL failed for %s: %s", key[:20], e)
            return False

    async def incr(self, key: str, ttl: int) -> int:
        """Increment a counter, setting its expiry on first use.

        Added for auth rate limiting. Done as one round trip in a pipeline
        rather than INCR-then-maybe-EXPIRE: between those two commands a
        crash — or simply losing the race with another worker — leaves a key
        with no TTL, and a counter that never resets locks the user out
        permanently rather than for a window.

        EXPIRE with NX only sets the TTL when there is not one already, so
        repeated calls inside a window extend nothing and the window stays
        fixed rather than sliding forward on every attempt.

        Raises rather than swallowing: the caller decides whether an
        unavailable limiter should fail open or closed, and that is not a
        decision the cache layer should make for it.
        """
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, ttl, nx=True)
            count, _ = await pipe.execute()
        return int(count)

    async def ping(self) -> bool:
        if not self._available:
            return False
        try:
            return await self._redis.ping()
        except redis.RedisError:
            return False

    async def close(self) -> None:
        if self._redis:
            await self._redis.aclose()
