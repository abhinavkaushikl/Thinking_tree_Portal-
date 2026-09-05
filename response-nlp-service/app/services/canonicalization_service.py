"""Concept canonicalization.

Decides two things for a validated concept, and keeps them separate:

  canonical_name  the form stored in ``concepts.canonical_name`` and shown to
                  a reader.
  dedup_key       the value the database's unique index computes, used to
                  decide whether a concept already exists.

The key is deliberately NOT stored as a column. The unique index in the initial
migration is on the expression ``lower(btrim(canonical_name))``, so the database
derives it — there is no second value that can drift out of sync with the name.
This class computes the same expression in Python only to *predict* what the
index will do, never as the source of truth.

Merging stays conservative for the reason stated in the NLP normalizer: a wrong
merge is silent and unrecoverable. "self-attention" and "intra-attention" remain
two concepts.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.logging import get_logger
from app.nlp.normalizer import normalize
from app.schemas.validation import ConceptType

logger = get_logger(__name__)

MAX_NAME_LENGTH = 255  # matches concepts.canonical_name


@dataclass(frozen=True, slots=True)
class CanonicalConcept:
    canonical_name: str
    concept_type: str
    dedup_key: str

    @property
    def is_valid(self) -> bool:
        return bool(self.canonical_name and self.dedup_key)


class CanonicalizationService:
    """Pure, deterministic. No I/O, no database access."""

    def canonicalize(
        self,
        name: str,
        concept_type: str | ConceptType = ConceptType.OTHER,
    ) -> CanonicalConcept:
        """Produce the stored form and the key the database will index on.

            "transformers"    -> "Transformer"
            "Transformer"     -> "Transformer"
            "self attention"  -> "Self-Attention"
            "Self-Attention"  -> "Self-Attention"
        """
        canonical = normalize(name)[:MAX_NAME_LENGTH].strip()
        return CanonicalConcept(
            canonical_name=canonical,
            concept_type=self._normalize_type(concept_type),
            dedup_key=self.dedup_key(canonical),
        )

    @staticmethod
    def dedup_key(canonical_name: str) -> str:
        """Mirror of the database's unique-index expression.

        Must stay character-for-character equivalent to
        ``lower(btrim(canonical_name))`` in the migration. A test asserts the
        two agree by round-tripping through PostgreSQL rather than trusting
        this comment.
        """
        return canonical_name.strip().lower()

    @staticmethod
    def _normalize_type(concept_type: str | ConceptType) -> str:
        """Coerce to a value the concepts CHECK constraint accepts.

        The column is constrained to ``^[a-z][a-z0-9_]{0,63}$``; an unknown
        label becomes 'other' rather than failing the insert, because losing a
        real concept over a bad label is the worse outcome.
        """
        if isinstance(concept_type, ConceptType):
            return concept_type.value
        return ConceptType.coerce(concept_type).value


canonicalization_service = CanonicalizationService()
