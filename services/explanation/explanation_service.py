"""
ExplanationService — the selection-explaining capability.

Knows nothing about FastAPI, HTTP, sessions or the database. It takes a piece
of text and returns a taught version of it, and it can be called from a route,
a script or a test with equal ease.
"""

import hashlib
import json

from services.explanation.explanation_prompt import (
    NO_CONTEXT,
    SYSTEM_PROMPT,
    explanation_prompt,
)
from services.explanation.schemas import ExplanationResponse
from utils.config_loader import load_config
from utils.logger import get_logger

# The project's logger, not logging.getLogger: the bare one attaches no handler,
# so every line this service wrote was silently discarded — including the
# exception detail that error handling deliberately keeps out of the response.
logger = get_logger(__name__)

# Fingerprint of what the model is actually asked for.
#
# Cached answers are keyed by it, so revising the prompt or the schema — the
# field DESCRIPTIONS included, which is where the length budget lives — retires
# every answer written under the old wording automatically. Without this a
# tightened prompt would keep serving the sprawling answers it was written to
# stop, and only for the passages readers had already looked at, which is the
# hardest version of that bug to notice.
_RECIPE = hashlib.sha256(
    (
        SYSTEM_PROMPT
        + json.dumps(ExplanationResponse.model_json_schema(), sort_keys=True)
    ).encode()
).hexdigest()[:12]


class ExplanationError(RuntimeError):
    """The explanation could not be produced. Carries nothing sensitive."""


class SelectionTooShortError(ValueError):
    """Nothing was selected, or nothing but whitespace."""


class SelectionTooLongError(ValueError):
    """More text than the configured ceiling allows."""

    def __init__(self, length: int, limit: int) -> None:
        super().__init__(f"Selection is {length} characters; the limit is {limit}.")
        self.length = length
        self.limit = limit


class ExplanationService:
    """Turns a selected passage into a story-shaped explanation."""

    def __init__(self, llm) -> None:
        """`llm` is the shared LLMService — see invoke_structured for why.

        Limits are read from config.yaml at construction, not baked in, so the
        ceiling can be raised for a deployment with a larger token budget
        without touching this file.
        """
        self._llm = llm
        settings = (load_config().get("explanation") or {})
        self._max_chars: int = int(settings.get("max_selection_chars", 4000))
        self._max_context_chars: int = int(settings.get("max_context_chars", 2000))
        self._cache_enabled: bool = bool(settings.get("cache", True))
        logger.info(
            "Explanation service initialized: max_selection=%d chars, cache=%s",
            self._max_chars,
            self._cache_enabled,
        )

    @property
    def max_selection_chars(self) -> int:
        """Published so the API can report the ceiling it enforced."""
        return self._max_chars

    def _cache_key(self, selected_text: str, context: str) -> str:
        # Context is part of the key: the same sentence pulled from two
        # different paragraphs is genuinely two different questions, because
        # the context is what resolves its pronouns.
        raw = f"explain-selection||{_RECIPE}||{selected_text}||{context}"
        return f"llm:{hashlib.sha256(raw.encode()).hexdigest()}"

    async def explain(
        self,
        selected_text: str,
        context: str | None = None,
    ) -> ExplanationResponse:
        """Explain a selection as a story.

        Raises SelectionTooShortError / SelectionTooLongError for input the
        model should never see, and ExplanationError for anything that goes
        wrong once it has. The caller maps those to status codes; nothing here
        knows what a status code is.
        """
        text = (selected_text or "").strip()
        if not text:
            raise SelectionTooShortError("No text was selected.")
        if len(text) > self._max_chars:
            raise SelectionTooLongError(len(text), self._max_chars)

        # Truncated rather than rejected: an over-long context is the client
        # being generous, and the selection is still perfectly explainable
        # without the far end of the paragraph. Only the selection itself is
        # worth failing over.
        supporting = (context or "").strip()
        if len(supporting) > self._max_context_chars:
            supporting = supporting[: self._max_context_chars].rsplit(" ", 1)[0] + "…"

        chain_input = {
            "selected_text": text,
            "context": supporting or NO_CONTEXT,
        }

        def build(client):
            # The chain the spec asks for, built per client so the fallback
            # models get their own bound copy rather than sharing the primary's.
            return explanation_prompt | client.with_structured_output(
                ExplanationResponse
            )

        try:
            result = await self._llm.invoke_structured(
                build,
                chain_input,
                ExplanationResponse,
                cache_key=self._cache_key(text, supporting) if self._cache_enabled else None,
            )
        except Exception as e:
            # Logged in full here; the caller gets a sentence. The reader must
            # never see a provider's stack trace, and the operator must never
            # have to guess what happened.
            logger.exception("Explanation failed for a %d-character selection", len(text))
            raise ExplanationError("Unable to generate explanation") from e

        if not isinstance(result, ExplanationResponse):
            logger.error("Structured output returned %s, not ExplanationResponse", type(result))
            raise ExplanationError("Unable to generate explanation")

        # A model can satisfy the schema and still hand back an empty story.
        # That validates but does not teach, so it is treated as a failure.
        if not result.core_idea.strip() or not result.story.strip():
            logger.error("Explanation came back structurally valid but empty")
            raise ExplanationError("Unable to generate explanation")

        return result
