"""
API Request/Response schemas.

These are the contracts between client and server.
Pydantic validates every incoming request automatically —
bad data gets rejected with a clear error before hitting any logic.
"""

from enum import Enum

from typing import Literal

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
    parent_generation_id: str | None = Field(
        default=None,
        description=(
            "Generation this section came from. Optional — defaults to the most "
            "recent generation in the session. Send it explicitly when drilling "
            "into two sections of the same course, which should produce siblings "
            "in the tree rather than a chain."
        ),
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


# =============================================================================
#  Terminology — prepared by the first call, revealed only on request
# =============================================================================


class TermMarker(BaseModel):
    """
    A term the reader MAY ask about.

    Deliberately carries no definition. The reading view must stay clean, and
    shipping definitions to the page would invite rendering them inline —
    exactly what this design is avoiding. The frontend needs only enough to
    attach a subtle affordance and, later, to ask about it.
    """

    term_id: str
    term: str
    difficulty: str = "medium"
    position: int | None = None
    has_explanation: bool = False
    # Depth of the node this term resolves to — NOT the depth it was found at.
    # A term inside a deep explanation that already lives on the page comes
    # back with depth 0, which is how the panel knows to mark it "you have
    # seen this" rather than presenting it as new ground.
    depth: int = 0


class TermsResponse(BaseModel):
    generation_id: str | None = None
    count: int = 0
    terms: list[TermMarker] = Field(default_factory=list)


class TrailStep(BaseModel):
    """One step in the path from the page down to the current term."""

    term_id: str
    term: str
    depth: int


class ExplainTermResponse(BaseModel):
    """The second agent's contextual explanation, for the side panel.

    Carries the terms found INSIDE the explanation, so the panel is itself
    readable-and-clickable — the recursion. Linked terms are included too: they
    point at a node that already exists shallower, so clicking one is instant
    and costs no LLM call.
    """

    term_id: str | None = None
    term: str
    explanation: str
    cached: bool = False
    depth: int = 0
    at_ceiling: bool = False
    trail: list[TrailStep] = Field(default_factory=list)
    terms: list[TermMarker] = Field(default_factory=list)


class TermTreeNode(BaseModel):
    """One node in the reader's exploration map — a page or a term.

    Pages are the spine: a drill-down hangs off the page it was opened from.
    Terms hang off the page they were clicked on, and nested terms off their
    parent term. That is what makes a term opened on page 3 sit under page 3
    rather than in a flat ring with everything else.
    """

    id: str
    parent_id: str | None = None
    kind: Literal["page", "term"] = "term"
    label: str
    depth: int
    difficulty: str = "medium"
    #  For a term: true once its explanation exists.
    explored: bool = False


class TermTreeResponse(BaseModel):
    topic: str = ""
    count: int = 0
    nodes: list[TermTreeNode] = Field(default_factory=list)


class QuestionOption(BaseModel):
    """One choice, carrying its own verdict.

    `why` is present on every option, right and wrong, so selecting one can be
    explained instantly without going back to the model.
    """

    id: str
    text: str
    correct: bool
    why: str = ""


class Question(BaseModel):
    id: str
    stem: str
    options: list[QuestionOption]
    explanation: str = ""
    #  A term from the reader's own tree, so "revise this" can deep-link to
    #  the node. Empty when the model named something not in the tree.
    revise: str = ""


class QuestionnaireRequest(BaseModel):
    #  "" means the whole tree. Otherwise a term to focus the paper on.
    focus: str = Field(default="", max_length=200)
    count: int = Field(default=10, ge=1, le=20)


class QuestionnaireResponse(BaseModel):
    """A paper set at the level the reader chose when they started."""

    topic: str = ""
    #  Echoed back so the UI can show the level rather than let the reader
    #  wonder why the questions feel the way they do.
    level: str = ""
    focus: str = ""
    questions: list[Question] = Field(default_factory=list)


class SessionSummaryResponse(BaseModel):
    """A recap of what the reader explored this session."""

    topic: str = ""
    #  How many terms the recap was written from — so the UI can be honest
    #  when there is very little to recap.
    term_count: int = 0
    summary: str = ""
