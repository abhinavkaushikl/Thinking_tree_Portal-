"""OpenAI-compatible provider using structured output.

Targets the OpenAI chat-completions API and anything that speaks it — Groq,
Together, vLLM, Ollama — via ``base_url``. The parent Think Tree service runs
on Groq, so keeping the base URL configurable means one provider class covers
both without a second implementation.

Output is obtained through a JSON schema, never parsed out of prose. There is
no regex anywhere in this file: if the payload is not valid JSON matching the
schema, that is an error to surface, not a string to salvage.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from pydantic import ValidationError

from app.core.config import settings
from app.core.logging import get_logger
from app.llm.base import (
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
    build_result,
)
from app.llm.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_json_schema, build_user_prompt
from app.schemas.validation import ConceptCandidate, ConceptType, ConceptValidationResult

logger = get_logger(__name__)


class OpenAIProvider:
    """Chat-completions provider with strict structured output."""

    name = "openai"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        temperature: float | None = None,
        allow_expansion: bool | None = None,
    ) -> None:
        self.api_key = api_key or settings.llm_api_key
        self.base_url = base_url or settings.llm_base_url
        self.model = model or settings.llm_model
        self.timeout = timeout if timeout is not None else settings.llm_timeout_seconds
        self.max_retries = (
            max_retries if max_retries is not None else settings.llm_max_retries
        )
        self.temperature = (
            temperature if temperature is not None else settings.llm_temperature
        )
        self.allow_expansion = (
            allow_expansion
            if allow_expansion is not None
            else settings.llm_allow_expansion
        )

        if not self.api_key:
            raise LLMProviderError(
                "LLM_API_KEY is not set. Use LLM_PROVIDER=mock to run without one."
            )

        self._client: Any = None

    def _get_client(self) -> Any:
        """Import and construct lazily.

        Keeps `openai` out of the import path for anyone running the mock
        provider, and keeps app startup from paying for a client it may never
        use.
        """
        if self._client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise LLMProviderError(
                    "The `openai` package is required for OpenAIProvider."
                ) from exc

            self._client = AsyncOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout=self.timeout,
                max_retries=0,  # retries are handled here, with our own logging
            )
        return self._client

    # --- payload handling ------------------------------------------------

    def _parse(self, content: str, candidates: list[str]) -> ConceptValidationResult:
        """Turn the raw payload into a validated result.

        Every failure below raises LLMResponseError rather than returning a
        partial result: a half-parsed judgement set is indistinguishable from a
        complete one downstream, and would quietly drop concepts.
        """
        try:
            payload = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMResponseError(f"Provider returned invalid JSON: {exc}") from exc

        if not isinstance(payload, dict):
            raise LLMResponseError(
                f"Expected a JSON object, got {type(payload).__name__}"
            )

        raw = payload.get("concepts")
        if raw is None:
            raise LLMResponseError("Payload is missing the 'concepts' key")
        if not isinstance(raw, list):
            raise LLMResponseError(
                f"'concepts' must be a list, got {type(raw).__name__}"
            )

        concepts: list[ConceptCandidate] = []
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                raise LLMResponseError(f"concepts[{index}] is not an object")
            try:
                concepts.append(
                    ConceptCandidate(
                        term=str(item.get("term", "")),
                        canonical_name=str(
                            item.get("canonical_name") or item.get("term", "")
                        ),
                        # An unrecognised label degrades to OTHER rather than
                        # failing the batch; a bad confidence does not, because
                        # it silently corrupts every threshold downstream.
                        concept_type=ConceptType.coerce(
                            item.get("concept_type", "other")
                        ),
                        explorable=bool(item.get("explorable", False)),
                        confidence=float(item.get("confidence", 0.0)),
                        reason=str(item.get("reason", "")),
                    )
                )
            except (ValidationError, TypeError, ValueError) as exc:
                raise LLMResponseError(
                    f"concepts[{index}] failed validation: {exc}"
                ) from exc

        return build_result(concepts, candidates, allow_expansion=self.allow_expansion)

    async def _call(
        self, response: str, candidates: list[str], topic: str | None = None
    ) -> str:
        client = self._get_client()
        completion = await client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": build_user_prompt(response, candidates, topic),
                },
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "concept_validation",
                    "schema": build_json_schema(),
                    "strict": True,
                },
            },
        )

        if not completion.choices:
            raise LLMResponseError("Provider returned no choices")

        content = completion.choices[0].message.content
        if not content:
            raise LLMResponseError("Provider returned an empty message")
        return content

    # --- contract --------------------------------------------------------

    async def validate_concepts(
        self,
        response: str,
        candidates: list[str],
        topic: str | None = None,
    ) -> ConceptValidationResult:
        if not candidates:
            return ConceptValidationResult(concepts=[])

        last: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                content = await asyncio.wait_for(
                    self._call(response, candidates, topic), timeout=self.timeout
                )
                return self._parse(content, candidates)

            except TimeoutError as exc:
                last = LLMTimeoutError(
                    f"Provider timed out after {self.timeout}s"
                )
                logger.warning(
                    "llm timeout",
                    extra={"attempt": attempt + 1, "timeout": self.timeout},
                )

            except LLMResponseError:
                # A schema violation is deterministic: the same prompt will
                # fail the same way, so retrying only burns quota and latency.
                raise

            except Exception as exc:  # noqa: BLE001 - normalised below
                last = LLMProviderError(f"Provider call failed: {exc}")
                logger.warning(
                    "llm call failed",
                    extra={"attempt": attempt + 1, "error": str(exc)},
                )

            if attempt < self.max_retries:
                # Exponential backoff: 0.5s, 1s, 2s.
                await asyncio.sleep(0.5 * (2**attempt))

        assert last is not None
        raise last

    @property
    def prompt_version(self) -> str:
        return PROMPT_VERSION
