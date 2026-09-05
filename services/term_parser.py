"""
Splits the first LLM call's output into the course and its terminology.

    raw response  ->  (course_markdown, [TermMetadata, ...])

EVERY FAILURE PATH RETURNS THE COURSE
─────────────────────────────────────
The course is what the reader is waiting for; the terms are an enhancement. So
a missing delimiter, malformed JSON, a wrong shape, or a term that does not
actually appear in the course all degrade to "no terms" — never to an error
that costs the reader their content.

The last of those is an anti-hallucination check, not a formatting one: a term
the model invented and did not use in the course cannot be highlighted in the
course, and would be an explanation of something the reader never read.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from prompts.templates import TERMS_DELIMITER
from utils.logger import get_logger

logger = get_logger(__name__)

MAX_TERMS = 25
MAX_TERM_LENGTH = 80
_VALID_DIFFICULTY = {"low", "medium", "high"}
# Models sometimes fence the JSON despite being told not to.
_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.MULTILINE)


@dataclass
class TermMetadata:
    term: str
    definition: str = ""
    relevance: str = ""
    context: str = ""
    difficulty: str = "medium"
    # Character offset of the term's first occurrence in the course text.
    # Lets the frontend attach the affordance without re-searching the text.
    position: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "term": self.term,
            "definition": self.definition,
            "relevance": self.relevance,
            "context": self.context,
            "difficulty": self.difficulty,
            "position": self.position,
        }


@dataclass
class ParsedGeneration:
    content: str
    terms: list[TermMetadata] = field(default_factory=list)
    # True when a terms block was present but unusable — worth a metric, and
    # distinct from a model that simply produced no terms.
    terms_failed: bool = False


def _clean(value: Any, limit: int = 600) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit].strip()


def _find_position(course: str, term: str) -> int | None:
    """First case-insensitive occurrence of the term in the course text."""
    match = re.search(re.escape(term), course, re.IGNORECASE)
    return match.start() if match else None


def parse(raw: str) -> ParsedGeneration:
    """Split a first-call response. Never raises."""
    if not raw:
        return ParsedGeneration(content="")

    if TERMS_DELIMITER not in raw:
        # The model produced a course and no terms block. Ordinary, not an
        # error: the reader still gets everything they asked for.
        return ParsedGeneration(content=raw.strip())

    course, _, tail = raw.partition(TERMS_DELIMITER)
    course = course.strip()
    payload = _FENCE.sub("", tail).strip()

    if not payload:
        return ParsedGeneration(content=course, terms_failed=True)

    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        # A trailing block truncated mid-object is the common case; salvage the
        # outermost braces before giving up.
        start, end = payload.find("{"), payload.rfind("}")
        if start < 0 or end <= start:
            logger.warning("Terms block was not valid JSON; course returned without terms")
            return ParsedGeneration(content=course, terms_failed=True)
        try:
            data = json.loads(payload[start : end + 1])
        except json.JSONDecodeError:
            logger.warning("Terms block unrecoverable; course returned without terms")
            return ParsedGeneration(content=course, terms_failed=True)

    raw_terms = data.get("terms") if isinstance(data, dict) else data
    if not isinstance(raw_terms, list):
        logger.warning("Terms block had unexpected shape: %s", type(raw_terms).__name__)
        return ParsedGeneration(content=course, terms_failed=True)

    terms: list[TermMetadata] = []
    seen: set[str] = set()

    for item in raw_terms:
        if not isinstance(item, dict):
            continue
        term = _clean(item.get("term"), MAX_TERM_LENGTH)
        if not term:
            continue

        key = term.lower()
        if key in seen:
            continue

        position = _find_position(course, term)
        if position is None:
            # Anti-hallucination: the model named something it did not write.
            logger.debug("Dropping term absent from the course: %r", term)
            continue

        difficulty = _clean(item.get("difficulty"), 12).lower()
        seen.add(key)
        terms.append(
            TermMetadata(
                term=term,
                definition=_clean(item.get("definition")),
                relevance=_clean(item.get("relevance")),
                context=_clean(item.get("context"), 1000),
                difficulty=difficulty if difficulty in _VALID_DIFFICULTY else "medium",
                position=position,
            )
        )
        if len(terms) >= MAX_TERMS:
            break

    logger.info("Parsed %d terms from generation (%d chars of course)", len(terms), len(course))
    return ParsedGeneration(content=course, terms=terms, terms_failed=False)
