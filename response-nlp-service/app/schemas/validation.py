"""LLM semantic-validation output."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ConceptType(StrEnum):
    """Classification assigned by the validator.

    A StrEnum rather than a free string so a typo from a model becomes a
    validation error at the boundary instead of a bad row later. Unknown values
    are coerced to OTHER by the parser rather than rejecting the whole batch —
    one odd label should not lose fifty good concepts.
    """

    TECHNICAL_CONCEPT = "technical_concept"
    TECHNICAL_TERM = "technical_term"
    ENTITY = "entity"
    ARCHITECTURE = "architecture"
    ALGORITHM = "algorithm"
    MODEL = "model"
    COMPONENT = "component"
    TECHNOLOGY = "technology"
    ORGANIZATION = "organization"
    PERSON = "person"
    PLACE = "place"
    EVENT = "event"
    SCIENTIFIC_CONCEPT = "scientific_concept"
    GENERIC_TERM = "generic_term"
    # Model numbers, standards, spec codes: IC-0909, SHA-256, RFC 2616. Opaque
    # by design, which is exactly why a reader clicks them.
    IDENTIFIER = "identifier"
    OTHER = "other"

    @classmethod
    def coerce(cls, value: str) -> ConceptType:
        try:
            return cls(str(value).strip().lower())
        except ValueError:
            return cls.OTHER


class ConceptCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    # The candidate string as supplied to the LLM. Kept so a returned concept
    # can be traced back to the NLP candidate it was judged from.
    term: str = Field(..., min_length=1)
    canonical_name: str = Field(..., min_length=1)
    concept_type: ConceptType
    explorable: bool
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str = ""

    @field_validator("term", "canonical_name")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("confidence")
    @classmethod
    def _finite(cls, v: float) -> float:
        # NaN passes ge/le silently — every comparison against it is False.
        # A NaN confidence would then sail through any downstream threshold.
        if v != v:
            raise ValueError("confidence must not be NaN")
        return v


class ConceptValidationResult(BaseModel):
    concepts: list[ConceptCandidate] = Field(default_factory=list)

    def __len__(self) -> int:
        return len(self.concepts)

    @property
    def explorable(self) -> list[ConceptCandidate]:
        return [c for c in self.concepts if c.explorable]

    @property
    def rejected(self) -> list[ConceptCandidate]:
        return [c for c in self.concepts if not c.explorable]

    def above(self, threshold: float) -> list[ConceptCandidate]:
        return [c for c in self.concepts if c.explorable and c.confidence >= threshold]
