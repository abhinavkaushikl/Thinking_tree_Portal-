"""LLM provider contract, errors, and output reconciliation.

The provider's job is narrow: send candidates, get structured judgements back.
Everything about *trusting* that output lives here rather than in any single
provider, so every provider — real, mock, or one added later — is held to the
same integrity rules.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.core.logging import get_logger
from app.nlp.normalizer import normalization_key
from app.schemas.validation import (
    ConceptCandidate,
    ConceptType,
    ConceptValidationResult,
)

logger = get_logger(__name__)


# --- errors --------------------------------------------------------------
# A distinct type per failure mode, because the caller's response differs:
# a timeout is worth retrying, a schema violation is not.


class LLMError(Exception):
    """Base for every provider failure."""


class LLMTimeoutError(LLMError):
    """The provider did not answer within the configured budget."""


class LLMResponseError(LLMError):
    """The provider answered, but the payload was unusable.

    Covers invalid JSON, a schema mismatch, and a confidence outside [0, 1].
    Not retryable on its own — the same prompt will usually fail the same way.
    """


class LLMProviderError(LLMError):
    """The call itself failed: transport, auth, rate limit, server error."""


# --- contract ------------------------------------------------------------


@runtime_checkable
class LLMProvider(Protocol):
    """Structural interface. Anything with this method is a provider."""

    async def validate_concepts(
        self,
        response: str,
        candidates: list[str],
        topic: str | None = None,
    ) -> ConceptValidationResult: ...


# --- anti-hallucination --------------------------------------------------


def reconcile_with_candidates(
    concepts: list[ConceptCandidate],
    candidates: list[str],
    *,
    allow_expansion: bool = False,
) -> list[ConceptCandidate]:
    """Drop anything the model invented, and account for what it omitted.

    Two failure modes, handled differently:

    HALLUCINATION — the model returns a concept that was never in the candidate
    list. Dropped by default. This layer classifies a fixed input set; a model
    free to add terms would silently reintroduce the ungrounded extraction that
    the NLP stage exists to prevent, and the invented term would be
    indistinguishable from a real one downstream. ``allow_expansion`` is the
    documented switch for when discovery becomes a deliberate feature.

    OMISSION — the model simply does not mention a candidate. Silently dropping
    it would make "rejected" and "never judged" indistinguishable, so the
    candidate is carried through as explicitly not explorable with a reason.
    The result is then total over the input: every candidate in, every candidate
    out.

    Matching is by normalization key, not string equality: a model that answers
    "Self-Attention" for the candidate "self attention" is correct, and a strict
    comparison would discard it as a hallucination.
    """
    by_key = {normalization_key(c): c for c in candidates if normalization_key(c)}
    seen: set[str] = set()
    kept: list[ConceptCandidate] = []

    for concept in concepts:
        key = normalization_key(concept.term) or normalization_key(concept.canonical_name)

        if key not in by_key:
            if allow_expansion:
                logger.info(
                    "accepting expanded concept",
                    extra={"term": concept.term},
                )
                kept.append(concept)
            else:
                logger.warning(
                    "rejected hallucinated concept",
                    extra={"term": concept.term, "canonical": concept.canonical_name},
                )
            continue

        if key in seen:
            logger.debug("duplicate judgement", extra={"term": concept.term})
            continue

        seen.add(key)
        # Restore the term exactly as supplied, so the caller can join the
        # judgement back to its NLP candidate without re-normalising.
        kept.append(concept.model_copy(update={"term": by_key[key]}))

    for key, original in by_key.items():
        if key in seen:
            continue
        logger.debug("candidate not judged", extra={"term": original})
        kept.append(
            ConceptCandidate(
                term=original,
                canonical_name=original,
                concept_type=ConceptType.OTHER,
                explorable=False,
                confidence=0.0,
                reason="Not returned by the validator; treated as not explorable.",
            )
        )

    return kept


def build_result(
    concepts: list[ConceptCandidate],
    candidates: list[str],
    *,
    allow_expansion: bool = False,
) -> ConceptValidationResult:
    return ConceptValidationResult(
        concepts=reconcile_with_candidates(
            concepts, candidates, allow_expansion=allow_expansion
        )
    )
