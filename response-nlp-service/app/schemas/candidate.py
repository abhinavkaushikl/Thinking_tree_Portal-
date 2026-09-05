"""Candidate extraction output."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CandidateSource(StrEnum):
    """Which extractor produced the candidate."""

    NOUN = "noun"
    NOUN_PHRASE = "noun_phrase"
    ENTITY = "entity"
    TERMINOLOGY = "terminology"


class CandidateTerm(BaseModel):
    model_config = ConfigDict(frozen=True)

    term: str = Field(..., min_length=1, description="Normalized canonical form")
    source: CandidateSource
    # Offsets into the ORIGINAL response text, pointing at the surface form.
    # They therefore do NOT slice back to `term`: the text may read
    # "Transformers" where `term` is "Transformer". Highlighting needs the
    # surface span; storage needs the canonical name; both are kept.
    start_position: int | None = None
    end_position: int | None = None

    @model_validator(mode="after")
    def _validate_span(self) -> CandidateTerm:
        both = (self.start_position is None) == (self.end_position is None)
        if not both:
            raise ValueError("start_position and end_position must both be set or unset")
        if self.start_position is not None:
            if self.start_position < 0:
                raise ValueError("start_position must be >= 0")
            if self.end_position <= self.start_position:  # type: ignore[operator]
                raise ValueError("end_position must be greater than start_position")
        return self


class CandidateExtractionResult(BaseModel):
    candidates: list[CandidateTerm] = Field(default_factory=list)

    def __len__(self) -> int:
        return len(self.candidates)

    @property
    def terms(self) -> list[str]:
        return [c.term for c in self.candidates]

    def by_source(self, source: CandidateSource) -> list[CandidateTerm]:
        return [c for c in self.candidates if c.source == source]
