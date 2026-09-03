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
        redis_url = os.getenv("REDIS_URL", config["redis"]["url"])
        self._redis: redis.Redis = redis.from_url(
            redis_url,
            decode_responses=True,
            socket_connect_timeout=5,
            retry_on_timeout=True,
        )
        logger.info("Cache service initialized: %s", redis_url)

    async def get(self, key: str) -> str | None:
        try:
            return await self._redis.get(key)
        except redis.RedisError as e:
            logger.warning("Redis GET failed for %s: %s", key[:20], e)
            return None

    async def set(self, key: str, value: str, ttl: int = 86400) -> None:
        try:
            await self._redis.set(key, value, ex=ttl)
        except redis.RedisError as e:
            logger.warning("Redis SET failed for %s: %s", key[:20], e)

    async def ping(self) -> bool:
        try:
            return await self._redis.ping()
        except redis.RedisError:
            return False

    async def close(self) -> None:
        await self._redis.aclose()
