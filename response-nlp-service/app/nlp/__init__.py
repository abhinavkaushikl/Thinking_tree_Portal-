"""Deterministic NLP candidate extraction.

Proposes concept candidates from response text using spaCy only. Explorability
is decided later; this package never calls an LLM.
"""

from app.nlp.candidate_filter import is_noise
from app.nlp.entity_extractor import extract_entities
from app.nlp.noun_extractor import extract_nouns
from app.nlp.normalizer import normalization_key, normalize
from app.nlp.phrase_extractor import extract_noun_phrases
from app.nlp.pipeline import (
    CandidateExtractor,
    extract_candidates,
    extract_candidates_async,
    get_extractor,
    load_model,
)
from app.nlp.terminology_extractor import build_matcher, extract_terminology

__all__ = [
    "CandidateExtractor",
    "build_matcher",
    "extract_candidates",
    "extract_candidates_async",
    "extract_entities",
    "extract_noun_phrases",
    "extract_nouns",
    "extract_terminology",
    "get_extractor",
    "is_noise",
    "load_model",
    "normalization_key",
    "normalize",
]
