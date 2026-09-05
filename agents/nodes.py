"""
Async Agent Nodes — pure functions with no I/O.

OLD vs NEW:
──────────────────────────────────────────────────────
OLD (CLI)                    NEW (API)
──────────────────────────────────────────────────────
input("topic?")         →   topic comes from HTTP POST body
console.print(result)   →   result returned as JSON response
sync llm.invoke()       →   async llm.invoke() (non-blocking)
blocks entire process   →   event loop handles other requests
──────────────────────────────────────────────────────

Each node:
  Input:  AgentState dict + LLMService
  Output: Updated AgentState dict
  Side effects: NONE (no print, no input, no file I/O)

This is what makes them testable and scalable.
"""

from agents.state import AgentState
from prompts.templates import (
    TERMS_DELIMITER,
    SESSION_SUMMARY_SYSTEM,
    SESSION_SUMMARY_USER,
    TERM_EXPLANATION_SUFFIX,
    TERM_EXPLANATION_SYSTEM,
    TERM_EXPLANATION_USER,
    TERM_TRAIL_BLOCK,
    TERM_EXTRACTION_SUFFIX,
    CLARIFICATION_SYSTEM,
    CLARIFICATION_USER,
    COURSE_GENERATION,
    DRILL_DOWN_SYSTEM,
    DRILL_DOWN_USER,
    LEVEL_ASSESSMENT_SYSTEM,
    LEVEL_ASSESSMENT_USER,
)
from services.llm_service import LLMService
from services.term_parser import parse as parse_generation
from utils.logger import get_logger

logger = get_logger(__name__)


async def clarify_topic(state: AgentState, llm: LLMService) -> AgentState:
    """
    Takes a raw topic → asks LLM to generate clarifying questions.
    Returns state with questions populated, ready for user to answer.
    """
    topic = state["topic"]
    try:
        questions = await llm.invoke(
            CLARIFICATION_SYSTEM,
            CLARIFICATION_USER.format(topic=topic),
        )
    except RuntimeError as e:
        logger.error("Clarification failed: %s", e)
        return {**state, "error": str(e)}

    return {
        **state,
        "clarification_questions": questions,
        "step": "clarify",
        "error": "",
    }


async def assess_level(state: AgentState, llm: LLMService) -> AgentState:
    """
    Takes user's clarification answers + level choice → LLM confirms level.
    Returns state with confirmed level.
    """
    try:
        assessment = await llm.invoke(
            LEVEL_ASSESSMENT_SYSTEM,
            LEVEL_ASSESSMENT_USER.format(
                topic=state["topic"],
                clarification=state.get("clarification_answers", ""),
                level_input=state["level"],
            ),
        )
    except RuntimeError as e:
        logger.error("Level assessment failed: %s", e)
        return {**state, "error": str(e)}

    detected_level = assessment.strip().split("\n")[0].strip().lower()
    if detected_level not in ("beginner", "intermediate", "pro"):
        detected_level = state["level"]

    return {
        **state,
        "level": detected_level,
        "step": "level",
        "error": "",
    }


async def generate_course(state: AgentState, llm: LLMService) -> AgentState:
    """
    Takes topic + level + context → generates full course structure.
    This is the heavy LLM call (~3-5 seconds).
    """
    level = state["level"]
    topic = state["topic"]
    context = state.get("context", topic)

    prompt_template = COURSE_GENERATION.get(level)
    if not prompt_template:
        return {**state, "error": f"Unknown level: {level}"}

    # ONE call does both jobs: the course, then a delimited terminology block.
    # A second extraction call would double first-paint latency for information
    # this call already has in context.
    system_prompt = prompt_template.format(topic=topic, context=context)
    system_prompt += TERM_EXTRACTION_SUFFIX.format(delimiter=TERMS_DELIMITER)

    try:
        raw = await llm.invoke(
            system_prompt,
            f"Generate a complete {level}-level course for: {topic}",
        )
    except RuntimeError as e:
        logger.error("Course generation failed: %s", e)
        return {**state, "error": str(e)}

    # Splitting never raises: a malformed terms block costs the terms, not the
    # course. See services/term_parser.
    parsed = parse_generation(raw)
    if parsed.terms_failed:
        logger.warning("Terminology block unusable for topic %r", topic)

    return {
        **state,
        "course_output": parsed.content,
        "pending_terms": [t.as_dict() for t in parsed.terms],
        "step": "course",
        "error": "",
    }


async def explain_term(
    llm: LLMService,
    *,
    term: str,
    topic: str,
    level: str,
    context: str,
    definition: str,
    relevance: str,
    trail: list[str] | None = None,
) -> tuple[str, list]:
    """
    SECOND AGENT — a contextual explanation for one term, on demand.

    Grounded in what the first call prepared: the passage the term appeared in,
    plus its definition and relevance. That grounding is what stops this
    becoming a dictionary lookup, and what disambiguates a term whose meaning
    depends on the surrounding topic ("Java" the island vs the language).

    Returns (explanation, terms). The explanation is itself a body of text with
    its own hard words, so this ONE call produces both — the same trick the page
    generation uses. A separate extraction pass would double the cost of every
    panel the reader opens.

    Caching is free here: LLMService keys its Redis cache on the prompt pair,
    and the prompt is built from (term, topic, trail, context, notes). The same
    term reached by the same path therefore hits the cache on the second ask.
    """
    trail_block = ""
    if trail:
        steps = "\n".join(f"  {i}. {t}" for i, t in enumerate(trail, 1))
        trail_block = TERM_TRAIL_BLOCK.format(steps=steps)

    system_prompt = TERM_EXPLANATION_SYSTEM.format(level=level or "beginner")
    system_prompt += TERM_EXPLANATION_SUFFIX.format(delimiter=TERMS_DELIMITER)

    raw = await llm.invoke(
        system_prompt,
        TERM_EXPLANATION_USER.format(
            term=term,
            topic=topic,
            trail=trail_block,
            context=context or "(no surrounding passage was recorded)",
            definition=definition or "(none prepared)",
            relevance=relevance or "(none prepared)",
        ),
    )

    # Same degradation as the page: a malformed terms block costs the terms,
    # never the explanation the reader is waiting for.
    parsed = parse_generation(raw)
    if parsed.terms_failed:
        logger.warning("Terminology block unusable for term %r", term)
    return parsed.content, parsed.terms


async def drill_down(
    state: AgentState, llm: LLMService, section: str
) -> AgentState:
    """
    Takes a specific module/section name → generates detailed content.
    """
    topic = state["topic"]
    level = state["level"]

    # A drill-down is a generated response like any other, so it gets the same
    # second job. Without this the affordance disappears exactly where the
    # reader is deepest in the material and most likely to hit an unfamiliar
    # term — the opposite of what the feature is for.
    system_prompt = DRILL_DOWN_SYSTEM.format(level=level)
    system_prompt += TERM_EXTRACTION_SUFFIX.format(delimiter=TERMS_DELIMITER)

    try:
        raw = await llm.invoke(
            system_prompt,
            DRILL_DOWN_USER.format(topic=topic, section=section, level=level),
        )
    except RuntimeError as e:
        logger.error("Drill-down failed: %s", e)
        return {**state, "error": str(e)}

    parsed = parse_generation(raw)
    if parsed.terms_failed:
        logger.warning("Terminology block unusable for section %r", section)

    return {
        **state,
        "course_output": parsed.content,
        "pending_terms": [t.as_dict() for t in parsed.terms],
        "step": "drill_down",
        "error": "",
    }


def _render_tree(terms: list[dict]) -> str:
    """The shape of the exploration, as an indented tree.

    Handed to the model separately from the text because structure carries
    meaning the prose does not: a term nested under another was reached from
    inside it, which usually means it was needed to understand the parent.
    Flattening that away loses exactly the relationships the document is
    supposed to explain.
    """
    children: dict[str | None, list[dict]] = {}
    known = {t["term_id"] for t in terms}
    for t in terms:
        parent = t["parent_term_id"] if t["parent_term_id"] in known else None
        children.setdefault(parent, []).append(t)

    lines: list[str] = []

    def walk(parent: str | None, prefix: str) -> None:
        kids = children.get(parent, [])
        for i, t in enumerate(kids):
            last = i == len(kids) - 1
            lines.append(f"{prefix}{'`-- ' if last else '|-- '}{t['term']}")
            walk(t["term_id"], prefix + ("    " if last else "|   "))

    walk(None, "")
    return "\n".join(lines) or "(nothing opened)"


# Roughly four characters per token. A budget, not a measurement — the point is
# to stay well clear of the context limit, not to predict it exactly.
_CHARS_PER_TOKEN = 4
_EXPLANATION_BUDGET = 22_000


def _render_explanations(terms: list[dict]) -> str:
    """Full text of what they read, newest-first until the budget runs out.

    Explanations run 200-320 words each, so twenty of them is a context window
    on its own — and this call also has to fit its own output. Newest first
    because the end of an exploration is where the reader went deepest and is
    least likely to remember; a term that falls off the budget is still named
    in the tree above, so the document can mention it without quoting it.
    """
    chunks: list[str] = []
    used = 0

    for t in reversed(terms):
        body = (t.get("explanation") or t.get("definition") or "").strip()
        if not body:
            continue
        block = f"### {t['term']}\n{body}\n"
        if used + len(block) > _EXPLANATION_BUDGET:
            chunks.append(
                f"### {t['term']}\n"
                f"{(t.get('definition') or '').strip() or '(no note recorded)'}\n"
            )
            used += 200
            continue
        chunks.append(block)
        used += len(block)

    # Back into reading order: the document should follow their path.
    return "\n".join(reversed(chunks)) or "(nothing read yet)"


async def summarize_learning(
    llm: LLMService, *, topic: str, terms: list[dict]
) -> str:
    """
    Build a revision document from everything the reader actually read.

    Three inputs, deliberately: the question, the SHAPE of the exploration, and
    the FULL TEXT of each explanation. The earlier version passed one-line
    definitions only, which meant the model was synthesising from the
    shallowest thing available and could not say anything true about how two
    concepts bind — it could only restate them.

    Caching is free: LLMService keys on the prompt, and the prompt is derived
    from what has been read. Asking again without reading anything new costs
    nothing.
    """
    prompt = SESSION_SUMMARY_USER.format(
        topic=topic or "(no topic recorded)",
        tree=_render_tree(terms),
        explanations=_render_explanations(terms),
    )
    logger.info(
        "Building revision document: %d terms, ~%d tokens of context",
        len(terms),
        len(prompt) // _CHARS_PER_TOKEN,
    )
    return await llm.invoke(SESSION_SUMMARY_SYSTEM, prompt)
