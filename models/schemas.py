"""
API Request/Response schemas.

These are the contracts between client and server.
Pydantic validates every incoming request automatically —
bad data gets rejected with a clear error before hitting any logic.
"""

from enum import Enum

from pydantic import BaseModel, Field


class ExpertiseLevel(str, Enum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    PRO = "pro"


class TopicRequest(BaseModel):
    topic: str = Field(
        min_length=1,
        max_length=500,
        description="The topic the user wants to learn",
        examples=["transformers", "quantum computing", "system design"],
    )


class ClarifyRequest(BaseModel):
    answers: str = Field(
        min_length=1,
        max_length=2000,
        description="User's answers to clarification questions",
    )
    level: ExpertiseLevel = Field(
        description="User's self-assessed expertise level",
    )


class DrillDownRequest(BaseModel):
    section: str = Field(
        min_length=1,
        max_length=500,
        description="The module/section to expand",
        examples=["Module 3: Attention Mechanism"],
    )


class SessionResponse(BaseModel):
    session_id: str
    step: str
    message: str = ""


class CourseResponse(BaseModel):
    session_id: str
    step: str
    topic: str
    level: str
    content: str
    error: str = ""


class ClarifyResponse(BaseModel):
    session_id: str
    step: str
    topic: str
    questions: str
    available_levels: list[dict] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    redis: bool
    version: str
