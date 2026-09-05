"""Redis caching.

Accelerator only. PostgreSQL is the source of truth and the service is fully
functional with Redis down — every cache operation degrades to a miss rather
than raising.
"""

from app.cache.redis_cache import (
    CONCEPTS_KEY,
    PROCESSING_KEY,
    RedisCache,
    close_cache,
    get_cache,
)

__all__ = [
    "CONCEPTS_KEY",
    "PROCESSING_KEY",
    "RedisCache",
    "close_cache",
    "get_cache",
]
