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
    CLARIFICATION_SYSTEM,
    CLARIFICATION_USER,
    COURSE_GENERATION,
    DRILL_DOWN_SYSTEM,
    DRILL_DOWN_USER,
    LEVEL_ASSESSMENT_SYSTEM,
    LEVEL_ASSESSMENT_USER,
)
from services.llm_service import LLMService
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

    try:
        course = await llm.invoke(
            prompt_template.format(topic=topic, context=context),
            f"Generate a complete {level}-level course for: {topic}",
        )
    except RuntimeError as e:
        logger.error("Course generation failed: %s", e)
        return {**state, "error": str(e)}

    return {
        **state,
        "course_output": course,
        "step": "course",
        "error": "",
    }


async def drill_down(
    state: AgentState, llm: LLMService, section: str
) -> AgentState:
    """
    Takes a specific module/section name → generates detailed content.
    """
    topic = state["topic"]
    level = state["level"]

    try:
        content = await llm.invoke(
            DRILL_DOWN_SYSTEM.format(level=level),
            DRILL_DOWN_USER.format(topic=topic, section=section, level=level),
        )
    except RuntimeError as e:
        logger.error("Drill-down failed: %s", e)
        return {**state, "error": str(e)}

    return {
        **state,
        "course_output": content,
        "step": "drill_down",
        "error": "",
    }
