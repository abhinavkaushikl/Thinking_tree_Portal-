"""LLM semantic validation.

The NLP layer proposes candidates; this layer decides which of them are
concepts worth exploring. It classifies a fixed input set and never discovers
terms on its own — see ``base.reconcile_with_candidates``.
"""

from app.llm.base import (
    LLMError,
    LLMProvider,
    LLMProviderError,
    LLMResponseError,
    LLMTimeoutError,
    build_result,
    reconcile_with_candidates,
)
from app.llm.mock_provider import MockLLMProvider
from app.llm.prompts import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_json_schema,
    build_user_prompt,
)

__all__ = [
    "PROMPT_VERSION",
    "SYSTEM_PROMPT",
    "LLMError",
    "LLMProvider",
    "LLMProviderError",
    "LLMResponseError",
    "LLMTimeoutError",
    "MockLLMProvider",
    "build_json_schema",
    "build_result",
    "build_user_prompt",
    "get_provider",
    "reconcile_with_candidates",
]


def get_provider(name: str | None = None) -> LLMProvider:
    """Build the configured provider.

    OpenAIProvider is imported inside the branch so the `openai` package stays
    optional for anyone running the mock.
    """
    from app.core.config import settings

    chosen = (name or settings.llm_provider).lower()

    if chosen == "mock":
        return MockLLMProvider(allow_expansion=settings.llm_allow_expansion)
    if chosen == "openai":
        from app.llm.openai_provider import OpenAIProvider

        return OpenAIProvider()
    raise ValueError(f"Unknown LLM provider: {chosen!r}")
