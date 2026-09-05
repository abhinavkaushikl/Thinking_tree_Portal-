"""FastAPI dependency wiring."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.session import SessionFactory, get_session
from app.llm import get_provider
from app.llm.base import LLMProvider
from app.repositories.generation import GenerationRepository
from app.repositories.generation_concept import GenerationConceptRepository
from app.repositories.processing import ProcessingRepository
from app.services.concept_processing_service import ConceptProcessingService

# One alias, used everywhere. Handlers depend on this rather than on
# get_session directly, so the transaction strategy can change in one place.
DbSession = Annotated[AsyncSession, Depends(get_session)]


async def get_generation_repository(
    session: DbSession,
) -> AsyncGenerator[GenerationRepository, None]:
    yield GenerationRepository(session)


async def get_processing_repository(
    session: DbSession,
) -> AsyncGenerator[ProcessingRepository, None]:
    yield ProcessingRepository(session)


async def get_generation_concept_repository(
    session: DbSession,
) -> AsyncGenerator[GenerationConceptRepository, None]:
    yield GenerationConceptRepository(session)


def get_llm_provider() -> LLMProvider:
    """The configured provider. Overridden in tests via dependency_overrides."""
    return get_provider()


def get_processing_service(
    provider: Annotated[LLMProvider, Depends(get_llm_provider)],
) -> ConceptProcessingService:
    """Built with the session FACTORY, not a request session.

    This service manages three distinct transactions — claim, work, and the
    failure note that has to survive the work's rollback. A single
    request-scoped session cannot express that, so it is deliberately not
    wired to `DbSession`.
    """
    return ConceptProcessingService(SessionFactory, provider)


GenerationRepo = Annotated[GenerationRepository, Depends(get_generation_repository)]
ProcessingRepo = Annotated[ProcessingRepository, Depends(get_processing_repository)]
ConceptLinkRepo = Annotated[
    GenerationConceptRepository, Depends(get_generation_concept_repository)
]
ProcessingService = Annotated[
    ConceptProcessingService, Depends(get_processing_service)
]
