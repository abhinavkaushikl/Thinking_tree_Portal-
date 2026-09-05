"""Deterministic provider requiring no API key.

Exists so the whole pipeline is runnable and testable offline, in CI, and by
anyone who has just cloned the repo. It applies a small rule set that mirrors
the decision boundary described in the prompt — it does not attempt to be a
language model, and its confidences are fixed per rule rather than meaningful.

Determinism is the point: the same candidates always produce the same
judgements, so tests of everything downstream have a stable fixture.
"""

from __future__ import annotations

import asyncio

from app.core.logging import get_logger
from app.llm.base import build_result
from app.nlp.candidate_filter import NOISE_WORDS
from app.nlp.normalizer import normalization_key, normalize
from app.schemas.validation import (
    ConceptCandidate,
    ConceptType,
    ConceptValidationResult,
)

logger = get_logger(__name__)

# Seeded vocabulary, keyed by normalization key so lookups are spelling-proof.
_SEED: dict[str, ConceptType] = {
    "transformer": ConceptType.ARCHITECTURE,
    "neuralnetwork": ConceptType.ARCHITECTURE,
    "convolutionalneuralnetwork": ConceptType.ARCHITECTURE,
    "recurrentneuralnetwork": ConceptType.ARCHITECTURE,
    "encoder": ConceptType.COMPONENT,
    "decoder": ConceptType.COMPONENT,
    "attention": ConceptType.TECHNICAL_CONCEPT,
    "selfattention": ConceptType.TECHNICAL_CONCEPT,
    "multiheadattention": ConceptType.TECHNICAL_CONCEPT,
    "crossattention": ConceptType.TECHNICAL_CONCEPT,
    "attentionmechanism": ConceptType.TECHNICAL_CONCEPT,
    "selfattentionmechanism": ConceptType.TECHNICAL_CONCEPT,
    "token": ConceptType.TECHNICAL_TERM,
    "tokenization": ConceptType.ALGORITHM,
    "embedding": ConceptType.TECHNICAL_CONCEPT,
    "wordembedding": ConceptType.TECHNICAL_CONCEPT,
    "contextualrepresentation": ConceptType.TECHNICAL_CONCEPT,
    "representation": ConceptType.TECHNICAL_CONCEPT,
    "backpropagation": ConceptType.ALGORITHM,
    "gradientdescent": ConceptType.ALGORITHM,
    "gradientdescentoptimization": ConceptType.ALGORITHM,
    "supervisedlearning": ConceptType.TECHNICAL_CONCEPT,
    "unsupervisedlearning": ConceptType.TECHNICAL_CONCEPT,
    "deeplearning": ConceptType.TECHNICAL_CONCEPT,
    "machinelearning": ConceptType.TECHNICAL_CONCEPT,
    "distributedcomputing": ConceptType.TECHNICAL_CONCEPT,
    "gpu": ConceptType.TECHNOLOGY,
    "cpu": ConceptType.TECHNOLOGY,
    "pytorch": ConceptType.TECHNOLOGY,
    "tensorflow": ConceptType.TECHNOLOGY,
    "bert": ConceptType.MODEL,
    "gpt": ConceptType.MODEL,
    "gptmodel": ConceptType.MODEL,
    "llm": ConceptType.MODEL,
    "openai": ConceptType.ORGANIZATION,
    "google": ConceptType.ORGANIZATION,
    "deepmind": ConceptType.ORGANIZATION,
}

# Generic nouns the spec names explicitly, plus the NLP layer's noise list.
# Reused rather than duplicated so the two layers cannot disagree about what
# "generic" means.
_GENERIC: frozenset[str] = frozenset(
    {normalization_key(w) for w in NOISE_WORDS if normalization_key(w)}
) | {
    normalization_key(w)
    for w in ("system", "process", "method", "approach", "technique", "information",
              "thing", "way", "part", "result", "aspect", "context", "order",
              "case", "number", "level", "detail", "overview")
}


class MockLLMProvider:
    """Rule-based stand-in for a real provider. Never performs I/O."""

    name = "mock"

    def __init__(self, *, allow_expansion: bool = False, latency: float = 0.0) -> None:
        self.allow_expansion = allow_expansion
        # Simulated latency, so timeout behaviour can be exercised without a
        # network. Zero by default to keep tests fast.
        self.latency = latency

    def _judge(self, candidate: str) -> ConceptCandidate:
        key = normalization_key(candidate)
        canonical = normalize(candidate) or candidate
        words = candidate.split()

        if key in _SEED:
            return ConceptCandidate(
                term=candidate,
                canonical_name=canonical,
                concept_type=_SEED[key],
                explorable=True,
                confidence=0.95,
                reason="Known technical concept.",
            )

        if key in _GENERIC:
            return ConceptCandidate(
                term=candidate,
                canonical_name=canonical,
                concept_type=ConceptType.GENERIC_TERM,
                explorable=False,
                confidence=0.9,
                reason="Generic noun with no independent meaning.",
            )

        # A compound inherits its head noun's emptiness: "useful information"
        # is no more explorable than "information", and qualifying a generic
        # noun with an adjective does not create a concept. Checked before the
        # compound rule, which would otherwise accept it on shape alone.
        head = normalization_key(words[-1]) if words else ""
        if len(words) > 1 and head in _GENERIC:
            return ConceptCandidate(
                term=candidate,
                canonical_name=canonical,
                concept_type=ConceptType.GENERIC_TERM,
                explorable=False,
                confidence=0.8,
                reason=f"Qualified generic noun ({words[-1]!r} carries no concept).",
            )

        # A multi-word or hyphenated term is a compound: someone bothered to
        # qualify a noun, which is weak but real evidence of a real concept.
        if len(words) > 1 or "-" in candidate:
            return ConceptCandidate(
                term=candidate,
                canonical_name=canonical,
                concept_type=ConceptType.TECHNICAL_CONCEPT,
                explorable=True,
                confidence=0.75,
                reason="Compound technical term.",
            )

        # An unknown single word. Kept, at low confidence, because this layer
        # feeds a threshold the caller controls — and losing a real concept is
        # worse than surfacing an uncertain one.
        return ConceptCandidate(
            term=candidate,
            canonical_name=canonical,
            concept_type=ConceptType.TECHNICAL_TERM,
            explorable=True,
            confidence=0.6,
            reason="Unrecognized single term; uncertain.",
        )

    async def validate_concepts(
        self,
        response: str,
        candidates: list[str],
        topic: str | None = None,
    ) -> ConceptValidationResult:
        """`topic` is accepted for interface parity and deliberately unused.

        A rule set cannot judge topical relevance, and pretending otherwise is
        worse than not trying. The obvious cheap proxy — does the candidate
        share a word with the topic? — was implemented and measured: it scored
        "Gross Domestic Product" as off-topic for the question "What is GDP?",
        because they share no literal token. It rejected every real concept
        while keeping nothing, so it was removed.

        Relevance judgement is exactly what a live provider is for; the topic
        reaches it through prompts.build_user_prompt. What the mock CAN do
        soundly is reject course scaffolding, which is lexical rather than
        semantic — see candidate_filter.PEDAGOGICAL_NOISE.
        """
        if not candidates:
            return ConceptValidationResult(concepts=[])

        if self.latency:
            await asyncio.sleep(self.latency)

        judged = [self._judge(c) for c in candidates]
        logger.debug(
            "mock validation complete",
            extra={"candidates": len(candidates), "explorable":
                   sum(1 for c in judged if c.explorable)},
        )
        # Routed through the same reconciler as a real provider, so the mock
        # cannot accidentally be held to a weaker contract than production.
        return build_result(judged, candidates, allow_expansion=self.allow_expansion)
