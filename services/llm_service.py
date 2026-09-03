"""
Async LLM Service with connection pooling and concurrency control.

WHY THIS EXISTS:
Old version: sync invoke() → blocks thread → 1 request at a time
New version: async ainvoke() + semaphore → N requests in parallel

HOW IT WORKS:
┌──────────────────────────────────────────────────────┐
│  Request 1 ──┐                                       │
│  Request 2 ──┤                                       │
│  Request 3 ──┼──► Semaphore (max 50) ──► ainvoke()  │
│  ...         │    "Only 50 can enter     (non-blocking│
│  Request 51 ─┘     at once, rest wait")   I/O)       │
└──────────────────────────────────────────────────────┘

The semaphore prevents us from overwhelming the LLM API.
ainvoke() is non-blocking — while waiting for LLM response,
the event loop handles other requests.
"""

import asyncio
import hashlib
import os

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq

from services.cache_service import CacheService
from utils.config_loader import load_config
from utils.logger import get_logger

load_dotenv()
logger = get_logger(__name__)


class LLMService:
    """
    Async LLM with:
    - Semaphore: controls max concurrent LLM calls
    - Cache-first: checks Redis before calling LLM
    - Non-blocking: uses ainvoke() so event loop stays free
    """

    def __init__(self, cache: CacheService) -> None:
        config = load_config()
        llm_config = config["llm"]
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise EnvironmentError("GROQ_API_KEY not found in environment variables")

        self._llm = ChatGroq(
            api_key=api_key,
            model=llm_config["model"],
            temperature=llm_config["temperature"],
            max_tokens=llm_config["max_tokens"],
        )
        self._cache = cache
        self._semaphore = asyncio.Semaphore(llm_config.get("max_concurrent", 50))
        self._cache_ttl = config["redis"].get("cache_ttl", 86400)
        logger.info(
            "LLM service initialized: model=%s, max_concurrent=%d",
            llm_config["model"],
            llm_config.get("max_concurrent", 50),
        )

    @staticmethod
    def _cache_key(system_prompt: str, user_prompt: str) -> str:
        raw = f"{system_prompt}||{user_prompt}"
        return f"llm:{hashlib.sha256(raw.encode()).hexdigest()}"

    async def invoke(self, system_prompt: str, user_prompt: str) -> str:
        """
        1. Check Redis cache → if hit, return immediately (0ms LLM cost)
        2. Acquire semaphore slot (wait if at max concurrency)
        3. Call LLM asynchronously (non-blocking)
        4. Cache the result in Redis
        5. Return response
        """
        cache_key = self._cache_key(system_prompt, user_prompt)

        try:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                logger.info("Cache HIT for key %s", cache_key[:20])
                return cached
        except Exception as e:
            logger.warning("Cache read failed (proceeding without cache): %s", e)

        async with self._semaphore:
            try:
                messages = [
                    SystemMessage(content=system_prompt),
                    HumanMessage(content=user_prompt),
                ]
                response = await self._llm.ainvoke(messages)
                result = response.content
            except Exception as e:
                logger.error("LLM invocation failed: %s", e)
                raise RuntimeError(f"Failed to get response from LLM: {e}") from e

        try:
            await self._cache.set(cache_key, result, ttl=self._cache_ttl)
            logger.info("Cache SET for key %s", cache_key[:20])
        except Exception as e:
            logger.warning("Cache write failed (response still returned): %s", e)

        return result
