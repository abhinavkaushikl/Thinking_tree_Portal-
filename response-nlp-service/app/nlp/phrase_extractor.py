"""Noun-phrase extraction via spaCy noun chunks."""

from __future__ import annotations

from spacy.tokens import Doc, Span

from app.nlp.candidate_filter import is_noise, strip_leading_determiner
from app.nlp.normalizer import normalize
from app.schemas.candidate import CandidateSource, CandidateTerm


def _trim(chunk: Span) -> tuple[str, int, int] | None:
    """Drop leading determiners and adjust the character span to match.

    The span must keep pointing at real text after trimming, or the UI would
    highlight the wrong characters — so the offset is recomputed from the
    retained substring rather than assumed.
    """
    text = chunk.text.strip()
    trimmed = strip_leading_determiner(text)
    if not trimmed:
        return None

    offset = text.find(trimmed)
    if offset < 0:
        return None

    start = chunk.start_char + offset
    return trimmed, start, start + len(trimmed)


def extract_noun_phrases(doc: Doc) -> list[CandidateTerm]:
    """Multi-word concepts: "neural network architecture", "self-attention".

    Noun chunks are the parser's own view of what forms a nominal unit, which
    is why this is the highest-precision source of multi-word candidates.
    """
    out: list[CandidateTerm] = []

    for chunk in doc.noun_chunks:
        # A pronoun chunk ("it", "they") is never a concept.
        if chunk.root.pos_ == "PRON":
            continue

        trimmed = _trim(chunk)
        if trimmed is None:
            continue
        surface, start, end = trimmed

        if is_noise(surface):
            continue

        term = normalize(surface)
        if not term or is_noise(term):
            continue

        out.append(
            CandidateTerm(
                term=term,
                source=CandidateSource.NOUN_PHRASE,
                start_position=start,
                end_position=end,
            )
        )

    return out
