from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.db.models import SourceSession


class SourceSessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_source(self, source_id: int) -> SourceSession | None:
        result = await self.session.execute(
            select(SourceSession).where(SourceSession.source_id == source_id)
        )
        return result.scalar_one_or_none()

    async def upsert(
        self,
        source_id: int,
        payload_encrypted: str,
        *,
        status: str = "valid",
        expires_at: datetime | None = None,
    ) -> SourceSession:
        existing = await self.get_by_source(source_id)
        now = utcnow()
        if existing is None:
            existing = SourceSession(
                source_id=source_id,
                payload_encrypted=payload_encrypted,
                status=status,
                expires_at=expires_at,
                created_at=now,
                updated_at=now,
            )
            self.session.add(existing)
        else:
            existing.payload_encrypted = payload_encrypted
            existing.status = status
            existing.expires_at = expires_at
            existing.updated_at = now
        await self.session.commit()
        await self.session.refresh(existing)
        return existing

    async def delete_by_source(self, source_id: int) -> bool:
        existing = await self.get_by_source(source_id)
        if existing is None:
            return False
        await self.session.delete(existing)
        await self.session.commit()
        return True
