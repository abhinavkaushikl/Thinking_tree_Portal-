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
