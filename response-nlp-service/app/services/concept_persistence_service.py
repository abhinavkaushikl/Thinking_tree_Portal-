"""Persist validated concepts for a generation.

    validated concepts  ->  concepts (canonical, shared)
                        ->  generation_concepts (this response's links)

Positions come from the NLP extraction, scores from the LLM validation, and the
two are joined on the candidate term — which is exactly why the reconciler in
``llm/base.py`` restores each judgement's ``term`` to the string that was
supplied. Without that, this join would silently miss every concept whose
canonical form differs from its surface form.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.nlp.normalizer import normalization_key
from app.repositories.concept import ConceptRepository
from app.repositories.generation_concept import (
    EXTRACTION_METHOD,
    EXTRACTION_VERSION,
    GenerationConceptRepository,
)
from app.schemas.candidate import CandidateExtractionResult
from app.schemas.validation import ConceptValidationResult

logger = get_logger(__name__)

DEFAULT_MIN_CONFIDENCE = 0.7


@dataclass(slots=True)
class PersistenceResult:
    generation_id: uuid.UUID
    concepts_created: int = 0
    concepts_reused: int = 0
    links_written: int = 0
    skipped_low_confidence: int = 0
    skipped_not_explorable: int = 0
    concept_names: list[str] = field(default_factory=list)

    @property
    def concepts_total(self) -> int:
        return self.concepts_created + self.concepts_reused


class ConceptPersistenceService:
    """Writes concepts and their links. Never commits.

    The transaction boundary belongs to the caller — the request, or a worker's
    unit of work. That is what makes persisting twelve concepts atomic: either
    the generation is fully processed or it is untouched, never half-linked.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.concepts = ConceptRepository(session)
        self.links = GenerationConceptRepository(session)

    async def persist(
        self,
        generation_id: uuid.UUID,
        validation: ConceptValidationResult,
        *,
        extraction: CandidateExtractionResult | None = None,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        extraction_method: str = EXTRACTION_METHOD,
        extraction_version: str = EXTRACTION_VERSION,
    ) -> PersistenceResult:
        """Persist every explorable concept above the confidence threshold.

        Idempotent: running it twice over the same inputs reuses the concept
        rows and refreshes the links in place, because both writes are upserts
        keyed on their natural identity.
        """
        result = PersistenceResult(generation_id=generation_id)

        # Character offsets, keyed so a candidate can be found regardless of
        # which spelling the validator echoed back.
        positions: dict[str, tuple[int | None, int | None]] = {}
        if extraction is not None:
            for candidate in extraction.candidates:
                key = normalization_key(candidate.term)
                if key and key not in positions:
                    positions[key] = (candidate.start_position, candidate.end_position)

        links: list[dict] = []
        seen: set[uuid.UUID] = set()

        for judged in validation.concepts:
            if not judged.explorable:
                result.skipped_not_explorable += 1
                continue
            if judged.confidence < min_confidence:
                result.skipped_low_confidence += 1
                continue

            concept, created = await self.concepts.get_or_create_concept(
                judged.canonical_name,
                judged.concept_type.value,
                description=judged.reason or None,
            )
            if created:
                result.concepts_created += 1
            else:
                result.concepts_reused += 1
            result.concept_names.append(concept.canonical_name)

            # Two candidate spellings can canonicalize to one concept. The
            # first span wins; the composite PK would reject the second anyway.
            if concept.concept_id in seen:
                continue
            seen.add(concept.concept_id)

            start, end = positions.get(
                normalization_key(judged.term),
                positions.get(normalization_key(judged.canonical_name), (None, None)),
            )

            links.append(
                {
                    "concept_id": concept.concept_id,
                    "relevance_score": judged.confidence,
                    "start_position": start,
                    "end_position": end,
                    "extraction_method": extraction_method,
                    "extraction_version": extraction_version,
                }
            )

        result.links_written = await self.links.create_many(generation_id, links)

        logger.info(
            "concepts persisted",
            extra={
                "generation_id": str(generation_id),
                # "created" is a reserved LogRecord attribute (the record
                # timestamp); using it raises KeyError inside logging itself.
                "concepts_created": result.concepts_created,
                "concepts_reused": result.concepts_reused,
                "links_written": result.links_written,
            },
        )
        return result
