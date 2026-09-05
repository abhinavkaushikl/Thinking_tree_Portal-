"""Candidate extraction pipeline.

    response text
         |
      spaCy parse            (once)
         |
    +----+----+----+----+
    |    |    |    |
   noun phrase entity terminology     (four independent extractors)
    |    |    |    |
    +----+----+----+----+
         |
     normalize
         |
      filter
         |
    deduplicate
         |
   candidate terms

This layer is a CANDIDATE GENERATOR. It does not decide what is explorable —
it proposes, deterministically and without a network call, and a later stage
judges. Every threshold in the package is tuned for recall for that reason.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache

import spacy
from spacy.language import Language
from spacy.tokens import Doc

from app.core.logging import get_logger
from app.nlp.entity_extractor import extract_entities
from app.nlp.noun_extractor import extract_nouns
from app.nlp.normalizer import normalization_key
from app.nlp.phrase_extractor import extract_noun_phrases
from app.nlp.terminology_extractor import build_matcher, extract_terminology
from app.schemas.candidate import (
    CandidateExtractionResult,
    CandidateSource,
    CandidateTerm,
)

logger = get_logger(__name__)

DEFAULT_MODEL = "en_core_web_sm"

# Which source wins when the same term is produced by several extractors.
# Terminology first: a POS-pattern match is the most specific statement that
# something is a technical term. A bare noun is the weakest signal, so it loses
# to every multi-word source that contains it.
SOURCE_PRIORITY: dict[CandidateSource, int] = {
    CandidateSource.TERMINOLOGY: 0,
    CandidateSource.ENTITY: 1,
    CandidateSource.NOUN_PHRASE: 2,
    CandidateSource.NOUN: 3,
}


@lru_cache(maxsize=2)
def load_model(name: str = DEFAULT_MODEL) -> Language:
    """Load and cache the spaCy pipeline.

    Loading costs ~0.5s and tens of MB, so it happens once per process. Cached
    rather than module-level so importing this module stays cheap and tests can
    reset it.
    """
    try:
        nlp = spacy.load(name)
    except OSError as exc:
        raise RuntimeError(
            f"spaCy model {name!r} is not installed. "
            f"Run: python -m spacy download {name}"
        ) from exc
    logger.info("spacy model loaded", extra={"model": name, "pipes": nlp.pipe_names})
    return nlp


def _dedupe(candidates: list[CandidateTerm]) -> list[CandidateTerm]:
    """Collapse candidates that name the same concept.

    Identity is the normalization key, not the display string, so
    "Self-Attention" from the terminology matcher and "self attention" from a
    noun chunk resolve to one candidate. The winner is chosen by source
    priority, then by earliest position — so the surviving offsets point at the
    term's first appearance in the text, which is what a reader expects a
    highlight to jump to.
    """
    best: dict[str, CandidateTerm] = {}

    for cand in candidates:
        key = normalization_key(cand.term)
        if not key:
            continue

        incumbent = best.get(key)
        if incumbent is None:
            best[key] = cand
            continue

        challenger_rank = SOURCE_PRIORITY[cand.source]
        incumbent_rank = SOURCE_PRIORITY[incumbent.source]

        if challenger_rank < incumbent_rank:
            best[key] = cand
        elif challenger_rank == incumbent_rank:
            a = cand.start_position
            b = incumbent.start_position
            if b is None or (a is not None and a < b):
                best[key] = cand

    # Document order: stable, reproducible, and the order a UI wants to
    # highlight in. Candidates without a position sort last.
    return sorted(
        best.values(),
        key=lambda c: (c.start_position is None, c.start_position or 0, c.term),
    )


class CandidateExtractor:
    """Deterministic candidate extraction. No I/O, no LLM, no randomness."""

    def __init__(self, model_name: str = DEFAULT_MODEL) -> None:
        self.model_name = model_name
        self.nlp = load_model(model_name)
        self.matcher = build_matcher(self.nlp)

    def parse(self, text: str) -> Doc:
        """Parse once. All four extractors read the same Doc.

        Re-parsing per extractor would cost four times the CPU for identical
        output, and is the obvious trap in a fan-out design like this one.
        """
        return self.nlp(text)

    def extract(self, text: str) -> CandidateExtractionResult:
        if not text or not text.strip():
            return CandidateExtractionResult(candidates=[])

        doc = self.parse(text)

        raw: list[CandidateTerm] = [
            *extract_terminology(doc, self.matcher),
            *extract_entities(doc),
            *extract_noun_phrases(doc),
            *extract_nouns(doc),
        ]

        candidates = _dedupe(raw)

        logger.debug(
            "candidates extracted",
            extra={
                "chars": len(text),
                "raw": len(raw),
                "deduped": len(candidates),
            },
        )
        return CandidateExtractionResult(candidates=candidates)


@lru_cache(maxsize=2)
def get_extractor(model_name: str = DEFAULT_MODEL) -> CandidateExtractor:
    """Process-wide extractor. Stateless, so sharing it is safe."""
    return CandidateExtractor(model_name)


def extract_candidates(text: str) -> CandidateExtractionResult:
    """Synchronous entry point. Use only outside the event loop.

    A spaCy parse is CPU-bound and takes ~90 ms on a 5 KB response. Calling
    this directly from a coroutine blocks the event loop for that whole time,
    so every concurrent request — including /health — stalls behind it. Draining
    a batch of 20 events would freeze the loop for nearly two seconds.

    Async callers must use `extract_candidates_async`.
    """
    return get_extractor().extract(text)


async def extract_candidates_async(text: str) -> CandidateExtractionResult:
    """Off-loop candidate extraction.

    `to_thread` rather than a process pool: spaCy's pipeline is Cython and
    releases the GIL for the bulk of its work, so a thread gives real
    parallelism here without paying to pickle the Doc across a process
    boundary. The model is loaded once per process and shared — it is
    read-only during a parse, so sharing it across threads is safe.
    """
    return await asyncio.to_thread(get_extractor().extract, text)
