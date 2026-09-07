"""
Selection explanation — turning a highlighted passage into an intuitive story.

Deliberately its own capability, separate from terminology extraction, concept
extraction, indexing, retrieval and the NLP pipeline. Those answer "what words
are in this text"; this answers "what is this text actually saying", which is a
different question with a different prompt and a different output shape.
"""

from services.explanation.explanation_service import (
    ExplanationError,
    ExplanationService,
    SelectionTooLongError,
    SelectionTooShortError,
)
from services.explanation.schemas import ExplanationResponse

__all__ = [
    "ExplanationService",
    "ExplanationResponse",
    "ExplanationError",
    "SelectionTooLongError",
    "SelectionTooShortError",
]
