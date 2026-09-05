from typing import Literal, TypedDict


class AgentState(TypedDict, total=False):
    session_id: str
    step: str
    topic: str
    clarification_questions: str
    clarification_answers: str
    level: Literal["beginner", "intermediate", "pro", ""]
    context: str
    course_output: str
    error: str
    # Id of the most recent generation persisted for this session. A drill-down
    # hangs off it, which is what makes the exploration tree a tree rather than
    # a flat list. None until the first course is generated.
    current_generation_id: str
    # Terminology from the most recent first-call, waiting to be persisted.
    # Held in state only between generation and storage — never rendered.
    pending_terms: list
