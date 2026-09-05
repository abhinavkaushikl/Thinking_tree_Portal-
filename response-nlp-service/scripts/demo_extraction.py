"""Demonstrate: response -> NLP -> candidate terms.

    python scripts/demo_extraction.py
    python scripts/demo_extraction.py "your own text here"
"""

from __future__ import annotations

import sys
from pathlib import Path

# Run from anywhere: `python scripts/demo_extraction.py` puts scripts/ on the
# path, not the project root, so `app` would not be importable.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.nlp import extract_candidates  # noqa: E402

SPEC_TEXT = (
    "Transformers use self-attention to model relationships between\n"
    "tokens. The encoder creates contextual representations."
)

RICHER_TEXT = (
    "A convolutional neural network is trained with supervised learning and "
    "gradient descent optimization. OpenAI released GPT models that rely on "
    "multi-head attention. The thing is, distributed computing on a GPU makes "
    "this 10x faster. See https://arxiv.org/abs/1706.03762 for details."
)


def show(text: str) -> None:
    print("=" * 74)
    print("RESPONSE")
    print("=" * 74)
    for line in text.splitlines():
        print(f"  {line}")

    result = extract_candidates(text)

    print()
    print("      |")
    print("      v   spaCy parse -> 4 extractors -> normalize -> filter -> dedupe")
    print("      |")
    print()
    print("=" * 74)
    print(f"CANDIDATE TERMS  ({len(result)})")
    print("=" * 74)
    print(f"  {'TERM':<34} {'SOURCE':<13} {'SPAN':<12} SURFACE")
    print(f"  {'-' * 34} {'-' * 13} {'-' * 12} {'-' * 16}")
    for c in result.candidates:
        span = f"[{c.start_position},{c.end_position}]"
        surface = text[c.start_position : c.end_position].replace("\n", " ")
        marker = "" if surface == c.term else f"  <- {surface!r}"
        print(f"  {c.term:<34} {c.source.value:<13} {span:<12}{marker}")

    print()
    counts: dict[str, int] = {}
    for c in result.candidates:
        counts[c.source.value] = counts.get(c.source.value, 0) + 1
    print("  by source: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    print()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        show(" ".join(sys.argv[1:]))
    else:
        show(SPEC_TEXT)
        show(RICHER_TEXT)
