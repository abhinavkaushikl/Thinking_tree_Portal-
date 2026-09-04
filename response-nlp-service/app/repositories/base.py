"""Repository base.

Repositories own query construction; services own orchestration. Keeping raw
``select()`` statements out of route handlers is what lets Batch 2 change how a
generation is fetched — add a join, add a cache — in one place.

A repository never commits. The session dependency owns the transaction
boundary, so a service can call three repositories and still get one atomic
write.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    model: type[ModelT]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, pk: Any) -> ModelT | None:
        """Fetch by primary key, using the identity map when already loaded."""
        return await self.session.get(self.model, pk)

    async def exists(self, pk: Any) -> bool:
        pk_col = next(iter(self.model.__mapper__.primary_key))
        stmt = select(func.count()).select_from(self.model).where(pk_col == pk)
        return bool(await self.session.scalar(stmt))

    async def count(self) -> int:
        return int(
            await self.session.scalar(select(func.count()).select_from(self.model)) or 0
        )
