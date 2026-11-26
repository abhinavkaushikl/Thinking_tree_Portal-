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
import re
import os

from dotenv import load_dotenv
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_groq import ChatGroq
from pydantic import BaseModel, ValidationError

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

        # One client per model, built once. The chain is the primary followed
        # by its fallbacks, in order.
        self._models: list[str] = [llm_config["model"]] + list(
            llm_config.get("fallback_models") or []
        )
        self._clients: dict[str, ChatGroq] = {
            name: ChatGroq(
                api_key=api_key,
                model=name,
                temperature=llm_config["temperature"],
                max_tokens=llm_config["max_tokens"],
            )
            for name in self._models
        }
        # Kept so anything still reaching for the single client keeps working.
        self._llm = self._clients[self._models[0]]
        self._cache = cache
        self._semaphore = asyncio.Semaphore(llm_config.get("max_concurrent", 50))
        self._cache_ttl = config["redis"].get("cache_ttl", 86400)
        logger.info(
            "LLM service initialized: model=%s, fallbacks=%s, max_concurrent=%d",
            self._models[0],
            self._models[1:] or "none",
            llm_config.get("max_concurrent", 50),
        )

    @staticmethod
    def _cache_key(
        system_prompt: str, user_prompt: str, max_tokens: int | None = None
    ) -> str:
        # The ceiling is part of the key: a cached answer written under a
        # smaller budget may be a truncated one, and serving that back to a
        # caller who asked for room would hide the very failure it prevents.
        raw = f"{system_prompt}||{user_prompt}"
        if max_tokens:
            raw = f"{raw}||max_tokens={max_tokens}"
        return f"llm:{hashlib.sha256(raw.encode()).hexdigest()}"

    async def invoke(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int | None = None,
    ) -> str:
        """
        1. Check Redis cache → if hit, return immediately (0ms LLM cost)
        2. Acquire semaphore slot (wait if at max concurrency)
        3. Call LLM asynchronously (non-blocking)
        4. Cache the result in Redis
        5. Return response

        `max_tokens` raises the output ceiling for one call. Most calls write
        prose and fit the configured default comfortably; a call that must
        return a large STRUCTURED document does not, and truncation there is
        not a shorter answer but an unparseable one. The cache key includes it,
        because the same prompt under a smaller ceiling is a different — and
        possibly truncated — result.
        """
        cache_key = self._cache_key(system_prompt, user_prompt, max_tokens)

        try:
            cached = await self._cache.get(cache_key)
            if cached is not None:
                logger.info("Cache HIT for key %s", cache_key[:20])
                return cached
        except Exception as e:
            logger.warning("Cache read failed (proceeding without cache): %s", e)

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]

        async with self._semaphore:
            result = await self._invoke_with_fallback(messages, max_tokens=max_tokens)

        try:
            if await self._cache.set(cache_key, result, ttl=self._cache_ttl):
                logger.info("Cache SET for key %s", cache_key[:20])
        except Exception as e:
            logger.warning("Cache write failed (response still returned): %s", e)

        return result

    async def invoke_structured(
        self,
        build_chain: Callable[[Any], Any],
        payload: dict,
        schema: type[BaseModel],
        *,
        cache_key: str | None = None,
    ) -> BaseModel:
        """Run a LangChain chain that must answer in a fixed shape.

        Exists so a caller wanting structured output does not have to choose
        between LangChain's chain composition and this service's resilience.
        A naked ChatGroq call would skip the semaphore, the retry and the model
        fallback chain — which means the newest endpoint would be the first to
        fall over under exactly the rate limit everything else survives.

        `build_chain` receives one client and returns the runnable to execute,
        so the caller keeps ownership of its own prompt and schema and this
        keeps ownership of which model runs it and how failures are handled.

        Cached as JSON rather than as a model instance: the cache is Redis, the
        value has to be a string either way, and validating on read means a
        schema change invalidates stale entries instead of silently loading
        them into the wrong shape.
        """
        if cache_key:
            try:
                cached = await self._cache.get(cache_key)
                if cached is not None:
                    logger.info("Cache HIT (structured) for key %s", cache_key[:20])
                    return schema.model_validate_json(cached)
            except ValidationError as e:
                # Written under an older schema. Falling through regenerates it.
                logger.info("Cached structured value no longer valid, regenerating: %s", e)
            except Exception as e:
                logger.warning("Cache read failed (proceeding without cache): %s", e)

        async with self._semaphore:
            result = await self._structured_with_fallback(build_chain, payload)

        if cache_key:
            try:
                await self._cache.set(
                    cache_key, result.model_dump_json(), ttl=self._cache_ttl
                )
            except Exception as e:
                logger.warning("Cache write failed (response still returned): %s", e)

        return result

    async def _structured_with_fallback(
        self, build_chain: Callable[[Any], Any], payload: dict
    ) -> BaseModel:
        """The model chain, for structured calls.

        Mirrors _invoke_with_fallback deliberately, including the reasons: retry
        before moving on, and never move on for a failure every model shares.

        One failure mode is unique to this path. A model can return a well-formed
        response that does not match the schema, or refuse to fill the tool call
        at all; LangChain raises rather than returning None. That is treated as
        worth trying the next model, because a smaller sibling frequently
        succeeds at a shape the primary fumbled.
        """
        last: Exception | None = None

        for index, name in enumerate(self._models):
            try:
                result = await self._structured_with_retry(
                    build_chain(self._clients[name]), payload
                )
                if index > 0:
                    logger.warning(
                        "Structured call served by fallback model %s (primary %s unavailable)",
                        name, self._models[0],
                    )
                return result
            except RuntimeError as e:
                last = e
                movable = self._should_fall_back(e) or self._is_malformed(e)
                if not movable or index == len(self._models) - 1:
                    raise
                logger.warning(
                    "Model %s failed structured call, falling back to %s: %s",
                    name, self._models[index + 1], str(e)[:140],
                )

        raise RuntimeError(f"Failed to get structured response from LLM: {last}")

    # A model that answered, but not in the shape it was asked for.
    _MALFORMED = ("validation", "parse", "json", "tool_call", "tool call",
                  "function call", "did not return", "invalid_request")

    @classmethod
    def _is_malformed(cls, exc: Exception) -> bool:
        text = str(exc).lower()
        return any(marker in text for marker in cls._MALFORMED)

    async def _structured_with_retry(
        self, chain, payload: dict, attempts: int = 3
    ) -> BaseModel:
        last: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                result = await chain.ainvoke(payload)
                if result is None:
                    # with_structured_output yields None when the model declined
                    # to call the tool. Not an exception, but not an answer.
                    raise ValueError("model returned no structured output")
                return result
            except Exception as e:
                last = e
                if not self._is_transient(e) or attempt == attempts:
                    logger.error("Structured LLM invocation failed: %s", e)
                    raise RuntimeError(
                        f"Failed to get structured response from LLM: {e}"
                    ) from e
                delay = self._retry_after(e) or 2 ** (attempt - 1)
                logger.warning(
                    "Structured call failed (attempt %d/%d), retrying in %.1fs: %s",
                    attempt, attempts, delay, str(e)[:160],
                )
                await asyncio.sleep(delay)

        raise RuntimeError(f"Failed to get structured response from LLM: {last}")

    # Rate limits are the expected failure on a shared tier, not an exceptional
    # one: a long revision document is a single large request, and Groq's
    # free-tier budget is per minute. Without a retry the reader simply sees
    # their request fail, having done nothing wrong.
    _TRANSIENT = ("rate limit", "rate_limit", "429", "too many requests",
                  "timeout", "timed out", "502", "503", "504",
                  "connection", "temporarily")

    @classmethod
    def _is_transient(cls, exc: Exception) -> bool:
        text = str(exc).lower()
        return any(marker in text for marker in cls._TRANSIENT)

    # Failures another MODEL could survive: this one is saturated, degraded or
    # gone. Distinct from _TRANSIENT, which is about waiting rather than moving.
    _FALLBACK_WORTHY = ("rate limit", "rate_limit", "429", "too many requests",
                        "quota", "model_not_found", "does not exist",
                        "decommissioned", "over capacity", "overloaded",
                        "500", "502", "503", "504")

    @classmethod
    def _should_fall_back(cls, exc: Exception) -> bool:
        text = str(exc).lower()
        return any(marker in text for marker in cls._FALLBACK_WORTHY)

    async def _invoke_with_fallback(self, messages, *, max_tokens: int | None = None) -> str:
        """Walk the model chain, retrying each before moving on.

        Retry first, THEN fall back. A brief rate limit clears in under a
        second, and burning that on a switch would serve a weaker model an
        answer the primary was about to give.

        The cache key does not include the model — deliberately. A correct
        answer is a correct answer, and re-generating it because a different
        model produced it would defeat the cache exactly when the service is
        already struggling.
        """
        last: Exception | None = None

        for index, name in enumerate(self._models):
            try:
                result = await self._invoke_with_retry(
                    messages, client=self._clients[name], max_tokens=max_tokens
                )
                if index > 0:
                    logger.warning(
                        "Served by fallback model %s (primary %s unavailable)",
                        name, self._models[0],
                    )
                return result
            except RuntimeError as e:
                last = e
                # An auth error or a malformed request fails identically on
                # every model, so trying the rest only adds latency.
                if not self._should_fall_back(e) or index == len(self._models) - 1:
                    raise
                logger.warning(
                    "Model %s unavailable, falling back to %s: %s",
                    name, self._models[index + 1], str(e)[:140],
                )

        raise RuntimeError(f"Failed to get response from LLM: {last}")

    async def _invoke_with_retry(
        self,
        messages,
        attempts: int = 3,
        client=None,
        *,
        max_tokens: int | None = None,
    ) -> str:
        """Call the model, retrying only failures a later attempt can resolve.

        A malformed request or a bad key fails identically every time, so it is
        raised immediately rather than burning the caller's latency on retries
        that cannot succeed.
        """
        last: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                target = client or self._llm
                response = await (
                    target.ainvoke(messages, max_tokens=max_tokens)
                    if max_tokens
                    else target.ainvoke(messages)
                )
                return response.content
            except Exception as e:
                last = e
                if not self._is_transient(e) or attempt == attempts:
                    logger.error("LLM invocation failed: %s", e)
                    raise RuntimeError(f"Failed to get response from LLM: {e}") from e

                # Provider-suggested wait if it gave one, else 1s, 2s, 4s.
                delay = self._retry_after(e) or 2 ** (attempt - 1)
                logger.warning(
                    "LLM call failed (attempt %d/%d), retrying in %.1fs: %s",
                    attempt, attempts, delay, str(e)[:160],
                )
                await asyncio.sleep(delay)

        raise RuntimeError(f"Failed to get response from LLM: {last}")

    @staticmethod
    def _retry_after(exc: Exception) -> float | None:
        """Groq puts the wait in its message: 'try again in 802.5ms'.

        Honouring it beats guessing — it is the one number that actually knows
        when the token budget refills.
        """
        match = re.search(
            r"try again in ([0-9.]+)\s*(ms|s)\b", str(exc), re.IGNORECASE
        )
        if not match:
            return None
        value = float(match.group(1))
        seconds = value / 1000 if match.group(2).lower() == "ms" else value
        # A small margin, and never long enough that the reader thinks it hung.
        return min(seconds + 0.25, 8.0)
