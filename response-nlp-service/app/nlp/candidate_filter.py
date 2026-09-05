"""Noise removal.

The asymmetry that drives every threshold here: this layer is a *candidate
generator*. A false positive costs one extra row that a later LLM stage
discards. A false negative is invisible and permanent — the concept can never
be recovered downstream. So every rule below rejects only what is obviously
not a concept, and anything ambiguous is kept.
"""

from __future__ import annotations

import re

# Contentless nouns. These pass POS filtering (they really are nouns) but name
# nothing explorable, which is why a POS tagger alone is not enough.
SEMANTIC_NOISE: frozenset[str] = frozenset({
    "thing", "things", "way", "ways", "part", "parts", "result", "results",
    "information", "something", "anything", "everything", "nothing",
    "someone", "anyone", "everyone", "kind", "kinds", "sort", "sorts",
    "type", "types", "case", "cases", "example", "examples", "instance",
    "instances", "number", "numbers", "amount", "amounts", "lot", "lots",
    "bit", "bits", "piece", "pieces", "item", "items", "aspect", "aspects",
    "factor", "factors", "point", "points", "area", "areas", "term", "terms",
    "word", "words", "idea", "ideas", "concept", "concepts", "topic",
    "topics", "subject", "subjects", "matter", "issue", "issues", "problem",
    "problems", "question", "questions", "answer", "answers", "reason",
    "reasons", "purpose", "purposes", "use", "uses", "need", "needs",
    "order", "place", "places", "side", "sides", "end", "ends", "beginning",
    "start", "middle", "time", "times", "today", "tomorrow", "yesterday",
    "day", "days", "year", "years", "people", "person", "group", "groups",
    "set", "sets", "list", "lists", "series", "range", "ranges", "level",
    "levels", "step", "steps", "stage", "stages", "process", "processes",
    "system", "systems", "method", "methods", "approach", "approaches",
    "technique", "techniques", "context", "detail", "details", "overview",
    "summary", "introduction", "conclusion", "section", "chapter",
})

# Course scaffolding — language about the lesson rather than the subject.
#
# DELIBERATELY SHORT, AND NOT MEANT TO GROW.
#
# The real filter for this is the relevance prompt, which rejects "language
# about the lesson rather than the subject" as a described category and needs
# no list. A word list cannot be completed — every new response register
# invents new scaffolding — so extending this set is a treadmill, not a fix.
#
# It survives only because the mock provider has no model behind it, and the
# service must stay useful with no API key. Anything this misses is caught
# downstream by a real provider. If you find yourself adding words here, add
# them to the prompt's description instead.
PEDAGOGICAL_NOISE: frozenset[str] = frozenset({
    "understanding", "takeaway", "takeaways", "recap", "objective",
    "objectives", "goal", "goals", "outcome", "outcomes", "exercise",
    "exercises", "quiz", "quizzes", "assignment", "homework", "practice",
    "resource", "resources", "reference", "references", "reading",
    "readings", "checklist", "worksheet", "lesson", "lessons", "module",
    "modules", "unit", "units", "chapter", "chapters", "curriculum",
    "syllabus", "prerequisite", "prerequisites", "recommendation",
    "recommendations", "tip", "tips", "note", "notes", "hint", "hints",
    "walkthrough", "tutorial", "demo", "demonstration", "explainer",
    "glossary", "cheatsheet", "roadmap", "milestone", "milestones",
    "week", "weeks", "session", "sessions", "agenda", "recapitulation",
})

# Determiners, auxiliaries and connectives. spaCy's own stopword list is also
# consulted at extraction time; this covers the head-word case explicitly.
STRUCTURAL_NOISE: frozenset[str] = frozenset({
    "the", "a", "an", "this", "that", "these", "those", "it", "its", "they",
    "them", "their", "he", "she", "him", "her", "we", "us", "our", "you",
    "your", "i", "me", "my", "who", "whom", "which", "what", "where", "when",
    "why", "how", "there", "here", "such", "some", "any", "all", "both",
    "each", "every", "other", "another", "same", "own", "one", "two", "many",
    "much", "more", "most", "less", "few", "several", "various", "different",
    "certain", "particular", "specific", "general", "common", "main", "key",
    "important", "possible", "available", "following", "above", "below",
})

NOISE_WORDS: frozenset[str] = SEMANTIC_NOISE | STRUCTURAL_NOISE | PEDAGOGICAL_NOISE

_URL = re.compile(r"^(https?://|www\.|\S+@\S+\.\S+)", re.IGNORECASE)

# Markdown structure that survives tokenisation.
#
# LLM responses are markdown, and spaCy has no idea that "#" is a heading
# marker rather than a word — so "## Module 4" becomes the candidate
# "## Module", and a bullet "* Plan your week" becomes "* Plan". These are
# formatting, not concepts, and no amount of POS tagging will say so.
_MARKDOWN_LEAD = re.compile(r"^\s*(?:#{1,6}|[*+\-]{1,3}|>|\d+[.)])\s*")
# Paired emphasis only — "**bold**" and "*italic*" are formatting.
#
# A LONE trailing marker is not: "A*" is a search algorithm, "C++" and "C#"
# are languages. Stripping every asterisk turned A* into A, which is a
# different thing entirely.
_MARKDOWN_PAIRS = re.compile(r"\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*|`([^`]+)`|_([^_]+)_")
_MARKDOWN_CHARS = re.compile(r"[#~|\[\]]")
# An unbalanced bracket means the span was cut mid-parenthetical:
# "(e.g., FTC Rule" is half a phrase, not a term.
_UNBALANCED = re.compile(r"^[(\[{]|[)\]}]$")
_HAS_LETTER = re.compile(r"[a-zA-Z]")
_PUNCT_ONLY = re.compile(r"^[^\w\s]+$")
_NUMERIC = re.compile(r"^[\d\s.,%$€£+\-/:x×]+$")

MIN_LENGTH = 2
MAX_LENGTH = 80
MAX_WORDS = 5


def strip_markdown(term: str) -> str:
    """Remove leading markdown structure and stray formatting characters.

    Applied before filtering so "## Module" is judged as "Module" rather than
    thrown away — the concept underneath is often real.
    """
    # Pairs BEFORE lead. The lead pattern eats a leading "**", which would
    # leave "Bold Term**" with an orphaned closer the pair matcher can no
    # longer see. The bullet case still works: "* Plan" has a space after the
    # marker, and the italic pattern requires a non-space, so it falls through
    # to the lead strip as intended.
    text = _MARKDOWN_PAIRS.sub(
        lambda m: next(g for g in m.groups() if g is not None), term
    )
    text = _MARKDOWN_LEAD.sub("", text)
    text = _MARKDOWN_CHARS.sub("", text)
    return text.strip(" \t.,;:!?\u2013\u2014")


def is_noise(term: str) -> bool:
    """True when the term should be discarded. Operates on the surface form."""
    text = term.strip()

    # Formatting artefacts, judged before anything else: a term that is only
    # markup has no concept under it at all.
    if (_MARKDOWN_CHARS.search(text) or _MARKDOWN_PAIRS.search(text)) and not strip_markdown(text):
        return True
    if _UNBALANCED.search(text):
        return True

    if len(text) < MIN_LENGTH or len(text) > MAX_LENGTH:
        return True
    if _PUNCT_ONLY.match(text) or not _HAS_LETTER.search(text):
        return True
    if _NUMERIC.match(text):
        return True
    if _URL.match(text):
        return True

    words = text.lower().split()
    if not words or len(words) > MAX_WORDS:
        return True

    # A single noise word is noise. A phrase merely containing one is not:
    # "attention mechanism" survives even though "mechanism" is generic, and
    # "the transformer" is handled by stripping the determiner, not by
    # rejecting the phrase.
    if len(words) == 1 and words[0] in NOISE_WORDS:
        return True

    # Every word structural => nothing of substance ("the other one").
    if all(w in STRUCTURAL_NOISE for w in words):
        return True

    # A lone letter, or a token like "s" left by bad tokenisation.
    if len(words) == 1 and len(words[0]) < MIN_LENGTH:
        return True

    return False


def strip_leading_determiner(term: str) -> str:
    """Drop a leading article/demonstrative from a phrase.

    spaCy's noun chunks include the determiner ("the encoder"), which would
    otherwise produce a candidate distinct from "encoder".
    """
    words = term.split()
    while len(words) > 1 and words[0].lower() in {
        "the", "a", "an", "this", "that", "these", "those", "its", "their",
        "our", "your", "his", "her", "such", "some", "any", "each", "every",
        "another", "other", "both", "all",
    }:
        words = words[1:]
    return " ".join(words)
