"""Named-entity extraction via spaCy NER."""

from __future__ import annotations

from spacy.tokens import Doc

from app.nlp.candidate_filter import is_noise
from app.nlp.normalizer import normalize
from app.schemas.candidate import CandidateSource, CandidateTerm

# Entity labels that can name an explorable concept.
#
# Excluded on purpose: DATE, TIME, PERCENT, MONEY, QUANTITY, ORDINAL,
# CARDINAL. Those are measurements inside an explanation, never things to
# explore — "1.5 billion parameters" is a fact about a model, not a concept.
CONCEPT_LABELS: frozenset[str] = frozenset({
    "ORG",          # OpenAI, Google
    "PRODUCT",      # PyTorch, BERT
    "PERSON",       # Vaswani
    "GPE",          # geopolitical
    "LOC",
    "EVENT",
    "WORK_OF_ART",  # "Attention Is All You Need"
    "LAW",
    "LANGUAGE",
    "NORP",
    "FAC",
})


def extract_entities(doc: Doc) -> list[CandidateTerm]:
    """Named entities whose label can plausibly denote a concept.

    On technical prose the small English model mislabels freely — it will call
    "Transformer" an ORG. That is acceptable here precisely because this layer
    only proposes candidates; the label is not stored, only the fact that
    something was recognised as a name.
    """
    out: list[CandidateTerm] = []

    for ent in doc.ents:
        if ent.label_ not in CONCEPT_LABELS:
            continue

        surface = ent.text.strip()
        if is_noise(surface):
            continue

        term = normalize(surface)
        if not term or is_noise(term):
            continue

        out.append(
            CandidateTerm(
                term=term,
                source=CandidateSource.ENTITY,
                start_position=ent.start_char,
                end_position=ent.start_char + len(ent.text),
            )
        )

    return out
