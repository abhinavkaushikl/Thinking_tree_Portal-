"""Orchestration across repositories, NLP and the LLM validator.

Exports are lazy (PEP 562) to break a real layering cycle:

    repositories.concept -> services.canonicalization_service

is legitimate — canonicalization is pure domain logic with no I/O, and the
repository needs it to compute the dedup key. But importing any module under
``app.services`` executes this ``__init__`` first, which would eagerly import
ConceptPersistenceService, which imports the repositories, which are still
half-initialized. Resolving the names on first attribute access instead keeps
``from app.services import ConceptPersistenceService`` working without forcing
that import at package-load time.
"""

from typing import TYPE_CHECKING, Any

from app.services.canonicalization_service import (
    CanonicalConcept,
    CanonicalizationService,
    canonicalization_service,
)

if TYPE_CHECKING:
    from app.services.concept_persistence_service import (
        ConceptPersistenceService,
        PersistenceResult,
    )

__all__ = [
    "CanonicalConcept",
    "CanonicalizationService",
    "ConceptPersistenceService",
    "PersistenceResult",
    "RecoveryReport",
    "RecoveryService",
    "build_recovery_service",
    "canonicalization_service",
]

_LAZY = {
    "ConceptPersistenceService": "app.services.concept_persistence_service",
    "PersistenceResult": "app.services.concept_persistence_service",
    "RecoveryService": "app.services.recovery_service",
    "RecoveryReport": "app.services.recovery_service",
    "build_recovery_service": "app.services.recovery_service",
}


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from importlib import import_module

        return getattr(import_module(_LAZY[name]), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
