"""Prompt and JSON schema for concept validation.

Kept in one module so the wording and the schema stay versioned together — a
prompt edit that contradicts the schema is the most common way structured
output starts failing.
"""

from __future__ import annotations

import json

from app.schemas.validation import ConceptType

PROMPT_VERSION = "concept-relevance@v4"

SYSTEM_PROMPT = """\
You are a relevance filter for a knowledge-exploration product.

A deterministic NLP pipeline has already extracted candidate terms from a \
response. Your only job is to decide which of those candidates deserve to \
become clickable, explorable concepts for a reader studying a given TOPIC.

You are a CLASSIFIER over a fixed list. Judge only the candidates you are \
given. Never introduce a term that is not in the list, however important it \
seems.

THE TEST
Apply one question to every candidate:

    "If a reader studying this TOPIC clicked this term, would a dedicated \
     explanation teach them something worth knowing about the TOPIC?"

If yes -> explorable = true. If no -> explorable = false.

WHAT PASSES
- A named thing with its own definition: a mechanism, method, model, \
  structure, quantity, phenomenon, tool, standard, organization, or person.
- A term a reader could reasonably look up and find a real explanation of.
- Terms that are narrower or broader than the TOPIC but genuinely part of it.
- ACRONYMS, CODES AND IDENTIFIERS naming a specific thing: model and part \
  numbers, standards, specs, protocols, file formats, gene or chemical codes \
  (IC-0909, SHA-256, RFC 2616, BERT-base, K-9). These are opaque to a reader \
  by design, which makes them among the MOST likely to be clicked — never \
  reject one for being short, unfamiliar, or looking like a serial number. \
  Keep the exact original casing, digits and hyphens in canonical_name, and \
  classify as "identifier" unless it clearly names an organization or person.

WHAT FAILS
- Words that only describe or qualify, and name nothing on their own \
  (an adjective, a measurement word, a container noun).
- Descriptive phrases assembled from ordinary words that are not an \
  established term in the field.
- Language about the lesson rather than the subject: anything referring to \
  the explanation itself, its structure, its exercises, its materials, or \
  the reader's progress through it. Such terms recur in every explanation \
  regardless of TOPIC, which is the signal that they teach nothing about it.
- Real terms from an unrelated field that happen to appear in the text.
- Fragments: partial phrases, formatting artifacts, or clipped spans.

CALIBRATION
- Judge against the TOPIC, not against how technical a term sounds. A \
  sophisticated phrase unrelated to the TOPIC still fails.
- Prefer the most specific correct form when a candidate list contains both a \
  term and a fragment of it.
- When genuinely uncertain, return explorable = false with a low confidence \
  rather than a confident guess. A missed concept costs one link; a wrong one \
  costs the reader's trust.

FIELDS
- canonical_name: the standard written form — singular, properly cased.
- concept_type: the closest listed category.
- confidence: your certainty in the explorable decision, 0.0 to 1.0.
- reason: one short clause naming why, in your own words.

Return exactly one object for EVERY candidate, in the order given."""


def build_user_prompt(
    response: str, candidates: list[str], topic: str | None = None
) -> str:
    """Build the classification prompt.

    `topic` is the user's own question. Without it the model can only ask "does
    this look like a technical term?", which is why generic-but-plausible
    phrases survive. With it, the far more useful question becomes available:
    "would someone exploring THIS topic want to click this?"
    """
    numbered = "\n".join(f"{i}. {c}" for i, c in enumerate(candidates, 1))
    header = ""
    if topic and topic.strip():
        header = (
            f"TOPIC THE READER ASKED ABOUT:\n{topic.strip()}\n\n"
            f"Judge every candidate against this topic. A term that is real but "
            f"unrelated to it is NOT explorable.\n\n"
        )
    return (
        f"{header}"
        f"RESPONSE TEXT:\n\"\"\"\n{response.strip()}\n\"\"\"\n\n"
        f"CANDIDATE TERMS ({len(candidates)}):\n{numbered}\n\n"
        f"Classify all {len(candidates)} candidates. "
        f"Use each candidate's exact spelling in the `term` field."
    )


def build_json_schema() -> dict:
    """Strict JSON schema for structured output.

    `additionalProperties: false` and a complete `required` list are what make
    OpenAI-compatible strict mode accept the schema — and what guarantee the
    parser never sees a missing field. The enum is generated from ConceptType
    so the two cannot drift.
    """
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["concepts"],
        "properties": {
            "concepts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "term",
                        "canonical_name",
                        "concept_type",
                        "explorable",
                        "confidence",
                        "reason",
                    ],
                    "properties": {
                        "term": {
                            "type": "string",
                            "description": "Exact candidate string as supplied.",
                        },
                        "canonical_name": {
                            "type": "string",
                            "description": "Standard singular, properly-cased form.",
                        },
                        "concept_type": {
                            "type": "string",
                            "enum": [t.value for t in ConceptType],
                        },
                        "explorable": {"type": "boolean"},
                        "confidence": {
                            "type": "number",
                            "description": "Certainty from 0.0 to 1.0.",
                        },
                        "reason": {"type": "string"},
                    },
                },
            }
        },
    }


def schema_as_text() -> str:
    """The schema inlined into the prompt, for providers without strict mode."""
    return json.dumps(build_json_schema(), indent=2)
