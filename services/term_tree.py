"""
The recursive terminology tree.

    page text ── term ── explanation ── term ── explanation ── …

Two rules make this a tree worth having rather than a pile of duplicate LLM
calls.

SHALLOWEST HOME WINS
────────────────────
A term's home is the shallowest place it has ever appeared in this session.

Consider a page that says "Transformers based on self-attention and masking".
A reader who knows attention clicks only "masking" — and masking's explanation
mentions attention again. Minting a new node there would spend an LLM call
explaining something the page already offered, and put a second copy of the
same idea in the tree.

So before creating a child term we ask: has this word already surfaced anywhere
shallower in this session? If so we link to that node instead. In a vaccines
session "immune system" appears in nearly every explanation; without this rule
it is generated at depth 1, again at depth 2, again at depth 3 — the same
answer, paid for each time.

The effect is that the tree records what is genuinely NEW at each step, rather
than repeating what the reader has already been shown.

NO CYCLES
─────────
Attention → Vector → Matrix → Attention is entirely plausible and would let a
reader loop forever. Any term already in the ancestry chain is suppressed. The
ancestry is loaded anyway to build the breadcrumb, so this costs nothing.
"""

import uuid
from dataclasses import dataclass, field

from utils.logger import get_logger

logger = get_logger(__name__)

# Past five levels an explanation becomes a definition of a definition. The
# ceiling is a product judgement, not a technical limit; at the ceiling the UI
# offers to promote the term to a real drill-down node instead.
MAX_DEPTH = 5


@dataclass
class Ancestor:
    term_id: str
    term: str
    depth: int


@dataclass
class TermResolution:
    """What to do with one candidate term found inside an explanation."""

    term: str
    #  create  — genuinely new here; make a child node
    #  link    — already lives shallower; point at that node, no LLM call ever
    #  suppress— it is in our own ancestry; showing it would invite a loop
    action: str
    existing_term_id: str | None = None
    existing_depth: int | None = None

    @property
    def is_new(self) -> bool:
        return self.action == "create"


@dataclass
class ResolvedTerms:
    create: list[str] = field(default_factory=list)
    link: dict[str, str] = field(default_factory=dict)   # term -> existing id
    suppressed: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (
            f"{len(self.create)} new, {len(self.link)} reused, "
            f"{len(self.suppressed)} suppressed"
        )


def _key(term: str) -> str:
    """Match on the word, not its punctuation or case.

    "Self-Attention", "self attention" and "self‑attention" (with a non-break
    hyphen — models emit these constantly) must all be recognised as the same
    word, or the dedup silently does nothing.
    """
    return "".join(ch for ch in term.lower() if ch.isalnum())


def resolve(
    candidates: list[str],
    *,
    ancestry: list[Ancestor],
    known: dict[str, tuple[str, int]],
    current_depth: int,
) -> ResolvedTerms:
    """
    Decide, for each candidate, whether to create / link / suppress.

    `known` maps a normalised term key to (term_id, depth) for every term
    already surfaced in this session. `ancestry` is the chain from the page
    down to the term whose explanation we just parsed.

    Pure and synchronous — the caller does the I/O. That keeps this testable
    without a database, which matters because a bug here is silent: you simply
    pay for duplicates and never see an error.
    """
    out = ResolvedTerms()
    ancestry_keys = {_key(a.term) for a in ancestry}
    seen_in_batch: set[str] = set()

    for raw in candidates:
        key = _key(raw)
        if not key or key in seen_in_batch:
            continue
        seen_in_batch.add(key)

        if key in ancestry_keys:
            out.suppressed.append(raw)
            continue

        found = known.get(key)
        if found is not None:
            existing_id, existing_depth = found
            # Only reuse something that lives at or above us. A node deeper in
            # a different branch is not "already known" to this reader — they
            # have never been shown it.
            if existing_depth <= current_depth:
                out.link[raw] = existing_id
                continue

        out.create.append(raw)

    logger.info("Term resolution: %s", out.summary)
    return out


def at_ceiling(depth: int) -> bool:
    """True when a term's children would exceed the depth ceiling."""
    return depth >= MAX_DEPTH
