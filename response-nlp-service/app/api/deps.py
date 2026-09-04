"""FastAPI dependency wiring."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.repositories.generation import GenerationRepository
from app.repositories.processing import ProcessingRepository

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


GenerationRepo = Annotated[GenerationRepository, Depends(get_generation_repository)]
ProcessingRepo = Annotated[ProcessingRepository, Depends(get_processing_repository)]
