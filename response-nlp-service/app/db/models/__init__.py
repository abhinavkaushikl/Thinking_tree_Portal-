"""Model registry.

Importing every model here is what populates ``Base.metadata``. Alembic's
autogenerate compares that registry against the live database, so a model that
is never imported is silently invisible to migrations.
"""

from app.db.base import Base
from app.db.models.concept import Concept
from app.db.models.generation import Generation
from app.db.models.generation_concept import GenerationConcept
from app.db.models.generation_term import GenerationTerm
from app.db.models.outbox import OutboxEvent, OutboxStatus
from app.db.models.response_processing import ConceptStatus, ResponseProcessing

__all__ = [
    "Base",
    "Concept",
    "ConceptStatus",
    "Generation",
    "GenerationConcept",
    "GenerationTerm",
    "OutboxEvent",
    "OutboxStatus",
    "ResponseProcessing",
]
