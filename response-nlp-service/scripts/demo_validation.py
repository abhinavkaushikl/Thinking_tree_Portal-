"""Demonstrate: response -> NLP candidates -> LLM -> validated concepts.

    python scripts/demo_validation.py
    python scripts/demo_validation.py "your own text"

Uses the mock provider by default, so it needs no API key and no network.
Set LLM_PROVIDER=openai and LLM_API_KEY=... to run it against a real model.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import settings  # noqa: E402
from app.llm import get_provider  # noqa: E402
from app.nlp import extract_candidates  # noqa: E402

TEXT = (
    "Transformers use self-attention to model relationships between tokens. "
    "The encoder creates contextual representations. This process gives the "
    "system useful information. Training relies on gradient descent "
    "optimization and distributed computing on a GPU."
)

RULE = "=" * 78


async def run(text: str) -> None:
    print(RULE)
    print("1. RESPONSE")
    print(RULE)
    for i in range(0, len(text), 74):
        print(f"  {text[i:i + 74]}")

    # --- NLP ---
    extraction = extract_candidates(text)
    candidates = extraction.terms

    print()
    print(RULE)
    print(f"2. NLP CANDIDATES  ({len(candidates)})   deterministic, no network")
    print(RULE)
    for c in extraction.candidates:
        print(f"  {c.term:<32} {c.source.value:<13} [{c.start_position},{c.end_position}]")

    # --- LLM ---
    provider = get_provider()
    result = await provider.validate_concepts(text, candidates)

    print()
    print(RULE)
    print(f"3. LLM VALIDATION  (provider: {settings.llm_provider})")
    print(RULE)
    print(f"  {'TERM':<30} {'EXPLORABLE':<11} {'TYPE':<21} {'CONF':<6} REASON")
    print(f"  {'-' * 30} {'-' * 11} {'-' * 21} {'-' * 6} {'-' * 14}")
    for c in sorted(result.concepts, key=lambda x: (-x.explorable, -x.confidence)):
        mark = "yes" if c.explorable else "no"
        print(
            f"  {c.canonical_name:<30} {mark:<11} {c.concept_type.value:<21} "
            f"{c.confidence:<6.2f} {c.reason}"
        )

    # --- result ---
    accepted = result.above(0.7)
    print()
    print(RULE)
    print(f"4. VALIDATED CONCEPTS  ({len(accepted)} at confidence >= 0.70)")
    print(RULE)
    for c in accepted:
        print(f"  * {c.canonical_name}  ({c.concept_type.value})")

    print()
    print(
        f"  {len(candidates)} candidates -> {len(result.explorable)} explorable "
        f"-> {len(accepted)} above threshold "
        f"({len(result.rejected)} rejected)"
    )
    print()


if __name__ == "__main__":
    asyncio.run(run(" ".join(sys.argv[1:]) if len(sys.argv) > 1 else TEXT))
