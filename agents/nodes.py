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

import hashlib
import json
import random
import re

from agents.state import AgentState
from prompts.templates import (
    TERMS_DELIMITER,
    TERM_REPAIR_SYSTEM,
    TERM_REPAIR_USER,
    QUESTION_LEVELS,
    QUESTIONNAIRE_SINGLE_NOTE,
    QUESTIONNAIRE_SYSTEM,
    QUESTIONNAIRE_USER,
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


async def _terms_or_repair(
    llm: LLMService, parsed, *, topic: str, level: str, what: str
):
    """Terms from the first call, or a focused second call if they never came.

    The first call is asked to write the content and then a terminology block.
    Models differ on whether they honour the second half: the smaller fallback
    models routinely return the content alone, which is exactly the situation
    this runs in, because a fallback only serves when the primary is down.

    The cost of not repairing is not a slightly worse page — it is a page with
    nothing clickable at all, which is the whole feature silently absent, and
    absent precisely when the service is already degraded. So a missing block
    is repaired rather than accepted.

    The repair output is fed back through the same parser, so the terms it
    produces get the same validation as any other — including the check that
    drops anything the model invented that is not actually in the text.
    """
    if parsed.terms:
        return parsed.terms

    if not parsed.content.strip():
        return parsed.terms

    logger.warning("No terminology in %s; asking for it separately", what)

    try:
        raw = await llm.invoke(
            TERM_REPAIR_SYSTEM.format(level=level or "intermediate"),
            TERM_REPAIR_USER.format(topic=topic, content=parsed.content),
        )
    except RuntimeError as e:
        # The page is still perfectly readable without terms. This is a
        # degraded feature, not a failed request.
        logger.warning("Terminology repair failed for %s: %s", what, e)
        return parsed.terms

    repaired = parse_generation(
        f"{parsed.content}\n{TERMS_DELIMITER}\n{raw.strip()}"
    )
    if repaired.terms:
        logger.info("Recovered %d terms for %s", len(repaired.terms), what)
    else:
        logger.warning("Terminology repair produced nothing usable for %s", what)
    return repaired.terms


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
    terms = await _terms_or_repair(
        llm, parsed, topic=topic, level=level, what=f"course {topic!r}"
    )

    return {
        **state,
        "course_output": parsed.content,
        "pending_terms": [t.as_dict() for t in terms],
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
    terms = await _terms_or_repair(
        llm, parsed, topic=topic, level=level, what=f"explanation of {term!r}"
    )
    return parsed.content, terms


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
    terms = await _terms_or_repair(
        llm, parsed, topic=topic, level=level, what=f"section {section!r}"
    )

    return {
        **state,
        "course_output": parsed.content,
        "pending_terms": [t.as_dict() for t in terms],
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


# --- Questionnaire -----------------------------------------------------------

DEFAULT_QUESTION_COUNT = 10
_DEFAULT_LEVEL = "intermediate"

# Ten questions, each with four options that carry their own reasoning, plus an
# explanation, runs well past the 4096 the prose calls are configured for. A
# truncated document is merely short; truncated JSON is unparseable, so this
# call buys the room rather than relying on the salvage path.
_QUESTIONNAIRE_MAX_TOKENS = 8192


def _extract_json(raw: str) -> dict:
    """Pull the JSON object out of a model response.

    Groq models are asked for bare JSON and usually comply, but a stray code
    fence or a sentence of preamble is common enough that failing the whole
    paper over it would be careless. Fences first, then the outermost braces.
    """
    text = raw.strip()

    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            pass

    salvaged = _salvage_questions(text)
    if salvaged:
        logger.warning(
            "Questionnaire response was truncated; salvaged %d complete questions",
            len(salvaged),
        )
        return {"questions": salvaged}

    raise ValueError("No JSON object in the response")


def _salvage_questions(text: str) -> list[dict]:
    """Recover the complete questions from a response that was cut off.

    A long paper can run past the model's output ceiling, and the cut almost
    always lands mid-object — which makes the whole array unparseable even
    though the first several questions arrived intact. Losing eight good
    questions to a ninth broken one is a worse outcome than a shorter paper,
    so the objects are scanned off one at a time by brace depth and each is
    parsed alone.
    """
    start = text.find('"questions"')
    if start == -1:
        return []
    start = text.find("[", start)
    if start == -1:
        return []

    found: list[dict] = []
    depth = 0
    begin = -1
    in_string = False
    escaped = False

    for i in range(start, len(text)):
        ch = text[i]

        # Braces inside a string literal are text, not structure.
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue

        if ch == "{":
            if depth == 0:
                begin = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and begin != -1:
                try:
                    found.append(json.loads(text[begin : i + 1]))
                except json.JSONDecodeError:
                    pass
                begin = -1
            elif depth < 0:
                break

    return found


def _shuffle(options: list[dict], seed: str) -> list[dict]:
    """Reorder the options so the answer is not always in the same place.

    Models park the correct answer on the second or third option far more
    often than chance, and a reader notices that long before they notice they
    are learning. Seeded on the question text so a given paper shuffles the
    same way every time it is served — a reader who reloads must not find the
    answers moved, and the Redis-cached copy must agree with a regenerated one.
    """
    rng = random.Random(hashlib.sha256(seed.encode()).hexdigest())
    shuffled = list(options)
    rng.shuffle(shuffled)
    return shuffled


def _clean_questions(payload: dict, valid_terms: set[str]) -> list[dict]:
    """Validate, repair where safe, and drop what cannot be trusted.

    A question with two correct answers or none is not a hard question, it is
    a broken one, and showing it teaches the reader something false. Dropping
    it costs one question out of ten; keeping it costs their trust in the
    other nine.
    """
    out: list[dict] = []

    for index, q in enumerate(payload.get("questions") or []):
        stem = (q.get("stem") or "").strip()
        raw_options = q.get("options") or []
        if not stem or len(raw_options) != 4:
            continue

        options = [
            {
                "text": (o.get("text") or "").strip(),
                "correct": bool(o.get("correct")),
                "why": (o.get("why") or "").strip(),
            }
            for o in raw_options
            if isinstance(o, dict)
        ]
        if len(options) != 4 or not all(o["text"] for o in options):
            continue
        if sum(o["correct"] for o in options) != 1:
            continue

        # `revise` deep-links back into the tree, so it has to name a term that
        # is actually there. An invented one would be a dead link; better to
        # show no link than one that goes nowhere.
        revise = (q.get("revise") or "").strip()
        if revise not in valid_terms:
            revise = ""

        options = _shuffle(options, f"{index}:{stem}")
        for letter, option in zip("abcd", options):
            option["id"] = letter

        out.append(
            {
                "id": f"q{len(out) + 1}",
                "stem": stem,
                "options": options,
                "explanation": (q.get("explanation") or "").strip(),
                "revise": revise,
            }
        )

    return out


async def build_questionnaire(
    llm: LLMService,
    *,
    topic: str,
    terms: list[dict],
    level: str,
    count: int = DEFAULT_QUESTION_COUNT,
    focus: str = "",
) -> list[dict]:
    """Set a paper from what the reader actually read.

    The whole answer key — including why each wrong option is wrong — comes
    back in this one call. Grading a choice then costs nothing, which is the
    only way "tell me why that was wrong" can be instant and survive a rate
    limit. Ten questions graded lazily would be eleven calls and eleven
    chances to fail.

    `level` is the reader's own choice from the start of the session. It is
    never re-asked and never inferred from their answers.
    """
    rubric = QUESTION_LEVELS.get(level) or QUESTION_LEVELS[_DEFAULT_LEVEL]
    system = QUESTIONNAIRE_SYSTEM.format(level_rubric=rubric)

    if focus:
        system += QUESTIONNAIRE_SINGLE_NOTE.format(term=focus)

    prompt = QUESTIONNAIRE_USER.format(
        topic=topic or "(no topic recorded)",
        tree=_render_tree(terms),
        explanations=_render_explanations(terms),
        count=count,
        level=level or _DEFAULT_LEVEL,
    )

    logger.info(
        "Setting questionnaire: %d terms, level=%s, count=%d, focus=%s",
        len(terms),
        level or _DEFAULT_LEVEL,
        count,
        focus or "(whole tree)",
    )

    raw = await llm.invoke(system, prompt, max_tokens=_QUESTIONNAIRE_MAX_TOKENS)

    try:
        payload = _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        logger.error("Questionnaire JSON was unreadable: %s", exc)
        raise ValueError("The model did not return a usable paper") from exc

    # Models over-deliver on a count as readily as they under-deliver, and a
    # paper whose length does not match what the reader was told is a small
    # broken promise. Trim rather than reject: the extras are perfectly good.
    questions = _clean_questions(payload, {t["term"] for t in terms})[:count]
    if not questions:
        raise ValueError("No usable questions in the response")

    logger.info(
        "Questionnaire ready: %d of %d questions survived validation",
        len(questions),
        len(payload.get("questions") or []),
    )
    return questions
