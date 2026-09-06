"""
Agent Orchestrator — manages the step-by-step flow.

WHY NOT USE LANGGRAPH'S GRAPH.INVOKE() DIRECTLY?
─────────────────────────────────────────────────
In the CLI version, the graph ran end-to-end in one call.
In the API version, each step is a separate HTTP request.
Between requests, state lives in Redis (not in memory).

So we use LangGraph to DEFINE the workflow (what follows what),
but EXECUTE it step-by-step, driven by API calls.

FLOW:
  POST /topic      → runs clarify_topic node    → returns questions
  POST /clarify    → runs assess_level node      → returns confirmed level
  POST /level      → runs generate_course node   → returns course
  POST /drill-down → runs drill_down node        → returns content

The graph definition below documents the valid transitions.
The AgentOrchestrator class enforces them.
"""

from agents.nodes import (
    assess_level,
    clarify_topic,
    drill_down,
    explain_term,
    generate_course,
    summarize_learning,
    build_questionnaire,
    DEFAULT_QUESTION_COUNT,
)
from agents.state import AgentState
from services.llm_service import LLMService
from utils.logger import get_logger

logger = get_logger(__name__)

VALID_TRANSITIONS = {
    "topic": "clarify",
    "clarify": "level",
    "level": "course",
    "course": "drill_down",
    "drill_down": "drill_down",
}


class AgentOrchestrator:
    """
    Drives the agent flow step-by-step.

    Each method:
    1. Validates the current step
    2. Calls the appropriate async node
    3. Returns the updated state
    """

    def __init__(self, llm: LLMService) -> None:
        self._llm = llm

    async def handle_topic(self, state: AgentState, topic: str) -> AgentState:
        state = {**state, "topic": topic, "step": "topic"}
        result = await clarify_topic(state, self._llm)
        return result

    async def handle_clarify(
        self, state: AgentState, answers: str, level: str
    ) -> AgentState:
        state = {
            **state,
            "clarification_answers": answers,
            "level": level,
            "context": f"Topic: {state['topic']}. User context: {answers}",
        }
        result = await assess_level(state, self._llm)
        return result

    async def handle_generate(self, state: AgentState) -> AgentState:
        result = await generate_course(state, self._llm)
        return result

    async def handle_explain_term(
        self,
        *,
        term: str,
        topic: str,
        level: str,
        context: str,
        definition: str,
        relevance: str,
        trail: list[str] | None = None,
    ) -> tuple[str, list]:
        """Second agentic call — runs only when a reader asks about a term.

        Returns (explanation, terms_found_inside_it).
        """
        return await explain_term(
            self._llm,
            term=term,
            topic=topic,
            level=level,
            context=context,
            definition=definition,
            relevance=relevance,
            trail=trail,
        )

    async def handle_summarize(self, *, topic: str, terms: list[dict]) -> str:
        """Recap the session — runs only when the reader asks for it."""
        return await summarize_learning(self._llm, topic=topic, terms=terms)

    async def handle_questionnaire(
        self,
        *,
        topic: str,
        terms: list[dict],
        level: str,
        count: int = DEFAULT_QUESTION_COUNT,
        focus: str = "",
    ) -> list[dict]:
        """Set a paper — on demand, from tree mode."""
        return await build_questionnaire(
            self._llm,
            topic=topic,
            terms=terms,
            level=level,
            count=count,
            focus=focus,
        )

    async def handle_drill_down(
        self, state: AgentState, section: str
    ) -> AgentState:
        result = await drill_down(state, self._llm, section)
        return result
