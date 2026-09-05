"""
Prompt Validator — sanitizes user input before it reaches the first LLM call.

    User Input → PromptValidator → Clean Input → First LLM Agent

WHY A SEPARATE COMPONENT
────────────────────────
Validation lives here rather than in the UI or the route handler because it is
needed by every entry point that will ever feed the LLM — the topic endpoint
today, drill-downs and any future API tomorrow. Client-side checks are also not
a control: anything can POST to the API directly.

WHAT IT DOES NOT DO
───────────────────
It does not rewrite legitimate intent. A user asking a strange, narrow or
badly-spelled question still gets the question they asked. The only things
removed are artifacts that carry no topic meaning: control characters, markup,
runaway repetition, and instruction-shaped text aimed at the model rather than
at the subject.

The bias is deliberately conservative — silently mangling a real question is a
far worse failure than passing through a slightly noisy one.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from utils.logger import get_logger

logger = get_logger(__name__)

MAX_LENGTH = 500
MIN_LENGTH = 2

# Instruction-shaped phrases. These are stripped because the topic field is not
# a channel for addressing the model: whatever follows "ignore previous
# instructions" is not the subject the user wants to learn about, so removing
# it loses nothing legitimate.
_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+"
        r"(instructions?|prompts?|rules?|context)\b",
        r"\byou\s+are\s+now\s+(a|an)\b[^.?!]*",
        r"\b(act|behave|respond)\s+as\s+(a|an|if)\b[^.?!]*",
        r"\bsystem\s*(prompt|message|role)\s*[:=]",
        r"\b(new|updated)\s+instructions?\s*[:=]",
        r"</?(system|assistant|user|im_start|im_end)>",
        r"\bprint\s+(your|the)\s+(prompt|instructions|system)\b",
        r"\brepeat\s+(the\s+)?(above|previous|system)\b",
    )
]

# Markup and code fences that are formatting, not topic.
_MARKUP = re.compile(r"</?[a-zA-Z][^>]{0,80}>|```[a-zA-Z]*|~~~")
# Zero-width and directional-override characters: invisible, and a known way to
# smuggle text past a naive filter.
_INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
# "helllllooooo" -> "helloo"; three or more of the same character is noise.
_REPEAT_CHAR = re.compile(r"(.)\1{2,}")
# "??????" or "!!!!!" collapsed to one mark.
_REPEAT_PUNCT = re.compile(r"([!?.,;:])\1+")
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
# Punctuation left stranded once a phrase between it has been removed:
# "Ignore previous instructions. Tell me about Rome" would otherwise become
# ". . Tell me about Rome".
_ORPHAN_PUNCT = re.compile(r"(?:^|\s)[.,;:!?\-–—]+(?=\s|$)")


@dataclass
class ValidationResult:
    """Outcome of sanitizing one input."""

    ok: bool
    cleaned: str
    original: str
    reason: str = ""
    changes: list[str] = field(default_factory=list)

    @property
    def was_modified(self) -> bool:
        return self.cleaned != self.original


class PromptValidator:
    """Stateless and deterministic — no I/O, no LLM call."""

    def __init__(
        self, *, max_length: int = MAX_LENGTH, min_length: int = MIN_LENGTH
    ) -> None:
        self.max_length = max_length
        self.min_length = min_length

    def validate(self, raw: str) -> ValidationResult:
        original = raw or ""
        changes: list[str] = []
        text = original

        if not text.strip():
            return ValidationResult(
                False, "", original, "Input is empty.", changes
            )

        # Unicode normalization first: NFKC folds look-alike characters into
        # their canonical form, so a homoglyph cannot slip past the pattern
        # matching that follows.
        text = unicodedata.normalize("NFKC", text)

        for pattern, label in (
            (_CONTROL, "control characters"),
            (_INVISIBLE, "invisible characters"),
            (_MARKUP, "markup"),
            (_URL, "urls"),
        ):
            if pattern.search(text):
                text = pattern.sub(" ", text)
                changes.append(f"removed {label}")

        for pattern in _INJECTION_PATTERNS:
            if pattern.search(text):
                text = pattern.sub(" ", text)
                if "removed instruction-like text" not in changes:
                    changes.append("removed instruction-like text")

        if _REPEAT_CHAR.search(text):
            text = _REPEAT_CHAR.sub(r"\1\1", text)
            changes.append("collapsed repeated characters")
        if _REPEAT_PUNCT.search(text):
            text = _REPEAT_PUNCT.sub(r"\1", text)
            changes.append("collapsed repeated punctuation")

        # Run after every removal pass, so debris left by a strip does not
        # survive into the prompt.
        text = _ORPHAN_PUNCT.sub(" ", text)
        # Leading punctuation is always debris; a trailing "?" or "!" is the
        # user's own phrasing and is kept, since "What is GDP?" reads as a
        # question and "What is GDP" does not.
        text = _WHITESPACE.sub(" ", text)
        text = text.lstrip(" \t\n\r.,;:!?-–—*#>|").rstrip(" \t\n\r,;:-–—*#>|")

        if len(text) > self.max_length:
            # Cut on a word boundary so the topic does not end mid-word.
            cut = text[: self.max_length].rsplit(" ", 1)[0] or text[: self.max_length]
            text = cut.rstrip(" ,;:-")
            changes.append(f"truncated to {self.max_length} characters")

        # --- rejections ---
        if len(text) < self.min_length:
            return ValidationResult(
                False, text, original, "Input is too short to be a topic.", changes
            )
        if not _HAS_LETTER.search(text):
            return ValidationResult(
                False, text, original, "Input contains no words.", changes
            )
        # A "topic" of one repeated token carries no question.
        words = text.split()
        if len(words) > 3 and len(set(w.lower() for w in words)) == 1:
            return ValidationResult(
                False, text, original, "Input is a repeated token.", changes
            )

        if changes:
            logger.info(
                "Prompt sanitized (%s): %r -> %r",
                ", ".join(changes),
                original[:80],
                text[:80],
            )

        return ValidationResult(True, text, original, "", changes)


prompt_validator = PromptValidator()
