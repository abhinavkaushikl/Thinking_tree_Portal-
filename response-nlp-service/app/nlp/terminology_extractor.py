"""Technical terminology via POS patterns.

Deliberately independent of the other extractors, and of spaCy's dependency
parse. It matches flat part-of-speech sequences with spaCy's Matcher, so the
patterns can be tuned — or replaced by a trained term-extraction model — without
touching anything else in the package.

Why this exists alongside noun chunks: the parser's chunker is built for general
English and routinely fails on dense technical prose, splitting
"gradient descent optimization" or refusing to chunk an adjective-noun pair it
does not recognise. Flat POS patterns catch those without needing the parse to
be correct.
"""

from __future__ import annotations

from spacy.language import Language
from spacy.matcher import Matcher
from spacy.tokens import Doc, Span

from app.nlp.candidate_filter import is_noise
from app.nlp.normalizer import normalize
from app.schemas.candidate import CandidateSource, CandidateTerm

# Matched with the Matcher, then reduced longest-first by _resolve_overlaps,
# so a pattern may safely subsume a shorter one.
_NOUNISH: dict = {"POS": {"IN": ["NOUN", "PROPN"]}}

TERMINOLOGY_PATTERNS: dict[str, list[list[dict]]] = {
    # ADJ+ NOUN+ — "contextual representation", "convolutional neural network".
    # The adjective is repeatable because technical terms stack modifiers:
    # a fixed ADJ NOUN NOUN pattern misses "convolutional neural network"
    # entirely, since "neural" is an ADJ and not a NOUN.
    #
    # Repetition is BOUNDED rather than "+". spaCy mistags freely on technical
    # prose — in "A convolutional neural network works." it tags "works" as
    # NOUN — and an unbounded noun run swallows the mistag, yielding
    # "Convolutional Neural Network Work". Explicit optional slots cap the
    # blast radius of any single bad tag at one token, and keep every match
    # within the filter's MAX_WORDS.
    "modifier_noun": [[
        {"POS": "ADJ"},
        {"POS": "ADJ", "OP": "?"},
        {"POS": {"IN": ["NOUN", "PROPN"]}},
        {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "?"},
    ]],
    # VBN NOUN+ — "distributed computing", "supervised learning",
    # "pretrained model", "masked attention".
    #
    # Matched on TAG rather than POS on purpose: spaCy tags an attributive past
    # participle as VERB/VBN, not ADJ, so these terms are invisible to any
    # adjective-based pattern. This one rule recovers a large slice of ML
    # vocabulary.
    "participle_noun": [[
        {"TAG": "VBN"},
        {"POS": {"IN": ["NOUN", "PROPN"]}},
        {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "?"},
    ]],
    # NOUN NOUN (NOUN) — "attention mechanism", "gradient descent optimization"
    "noun_compound": [[
        _NOUNISH,
        _NOUNISH,
        {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "?"},
    ]],
    # Hyphenated compound, optionally followed by a head noun —
    # "self-attention", "self-attention mechanism"
    "compound_noun": [[
        {"POS": {"IN": ["NOUN", "PROPN", "ADJ"]}},
        {"TEXT": "-"},
        {"POS": {"IN": ["NOUN", "PROPN", "ADJ"]}},
        {"POS": {"IN": ["NOUN", "PROPN"]}, "OP": "?"},
    ]],
    # A standalone proper noun — "Transformer", "PyTorch"
    "propn": [[{"POS": "PROPN"}]],
}


def build_matcher(nlp: Language) -> Matcher:
    matcher = Matcher(nlp.vocab)
    for name, patterns in TERMINOLOGY_PATTERNS.items():
        matcher.add(name, patterns)
    return matcher


def _resolve_overlaps(spans: list[Span]) -> list[Span]:
    """Keep the longest non-overlapping spans.

    Without this, "convolutional neural network" also yields "neural network"
    and "convolutional neural" — three candidates for one concept. Sorting by
    length descending and claiming tokens greedily keeps the most specific.
    """
    ordered = sorted(spans, key=lambda s: (-(s.end - s.start), s.start))
    claimed: set[int] = set()
    kept: list[Span] = []

    for span in ordered:
        positions = set(range(span.start, span.end))
        if positions & claimed:
            continue
        claimed |= positions
        kept.append(span)

    return sorted(kept, key=lambda s: s.start)


def extract_terminology(doc: Doc, matcher: Matcher) -> list[CandidateTerm]:
    """Multi-word technical terms matching a POS pattern."""
    raw = [doc[start:end] for _, start, end in matcher(doc)]

    # Drop spans that end on a trailing hyphen, which the optional-token
    # pattern can produce on input like "state-of-the-art".
    usable = [s for s in raw if s and s[-1].text != "-" and s[0].text != "-"]

    out: list[CandidateTerm] = []
    for span in _resolve_overlaps(usable):
        surface = span.text.strip()
        if is_noise(surface):
            continue

        # A single-token match is only interesting when it is a proper noun;
        # plain nouns are already covered by the noun extractor.
        if len(span) == 1 and span[0].pos_ != "PROPN":
            continue

        term = normalize(surface)
        if not term or is_noise(term):
            continue

        out.append(
            CandidateTerm(
                term=term,
                source=CandidateSource.TERMINOLOGY,
                start_position=span.start_char,
                end_position=span.end_char,
            )
        )

    return out
