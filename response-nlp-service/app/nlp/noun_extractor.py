"""Single-token noun extraction (NOUN, PROPN)."""

from __future__ import annotations

from spacy.tokens import Doc

from app.nlp.candidate_filter import is_noise
from app.nlp.normalizer import normalize
from app.schemas.candidate import CandidateSource, CandidateTerm

TARGET_POS: frozenset[str] = frozenset({"NOUN", "PROPN"})


def _is_hyphen_fragment(token) -> bool:  # type: ignore[no-untyped-def]
    """True when this token is one half of a hyphenated compound.

    spaCy tokenises "self-attention" as ["self", "-", "attention"], so a naive
    noun pass emits "Self" and "Attention" as separate candidates — both wrong,
    and "Self" is not even a concept. The compound is already captured whole by
    the phrase and terminology extractors, so the fragments are dropped here.

    The whitespace check matters: "self - attention" (spaced dashes) is a
    genuine separate usage, not a compound.
    """
    doc = token.doc
    i = token.i

    prev = doc[i - 1] if i > 0 else None
    if prev is not None and prev.text == "-" and prev.whitespace_ == "":
        if i - 2 >= 0 and doc[i - 2].whitespace_ == "":
            return True

    nxt = doc[i + 1] if i + 1 < len(doc) else None
    if nxt is not None and nxt.text == "-" and token.whitespace_ == "":
        return True

    return False


def extract_nouns(doc: Doc) -> list[CandidateTerm]:
    """Every noun and proper noun, as its own candidate.

    The widest net of the four extractors, and the one that catches a technical
    term the parser failed to group into a chunk. Duplicates with the phrase
    extractor are expected and resolved in the pipeline, not here — each
    extractor stays independently testable.
    """
    out: list[CandidateTerm] = []

    for token in doc:
        if token.pos_ not in TARGET_POS:
            continue
        if token.is_stop or token.is_punct or token.is_space or token.like_num:
            continue
        if token.like_url or token.like_email:
            continue
        if _is_hyphen_fragment(token):
            continue

        surface = token.text.strip()
        if is_noise(surface):
            continue

        term = normalize(surface)
        if not term or is_noise(term):
            continue

        out.append(
            CandidateTerm(
                term=term,
                source=CandidateSource.NOUN,
                start_position=token.idx,
                end_position=token.idx + len(token.text),
            )
        )

    return out
