from datetime import timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.exceptions import SessionCryptoError
from app.core.security import utcnow
from app.core.session_crypto import decrypt_session_payload, encrypt_session_payload
from app.repositories.source_sessions import SourceSessionRepository


class SessionService:
    """Encrypted per-source session storage backed by PostgreSQL."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.repo = SourceSessionRepository(session)
        self.settings = settings

    async def load(self, source_id: int) -> dict[str, Any] | None:
        row = await self.repo.get_by_source(source_id)
        if row is None or row.status != "valid":
            return None
        if row.expires_at is not None and row.expires_at <= utcnow():
            return None
        try:
            return decrypt_session_payload(
                row.payload_encrypted,
                self.settings.session_encryption_key,
            )
        except SessionCryptoError:
            return None

    async def save(
        self,
        source_id: int,
        payload: dict[str, Any],
        ttl_minutes: int | None = None,
    ) -> None:
        ttl = ttl_minutes if ttl_minutes is not None else self.settings.session_default_ttl_minutes
        encrypted = encrypt_session_payload(payload, self.settings.session_encryption_key)
        expires_at = utcnow() + timedelta(minutes=ttl)
        await self.repo.upsert(
            source_id,
            encrypted,
            status="valid",
            expires_at=expires_at,
        )

    async def delete(self, source_id: int) -> None:
        await self.repo.delete_by_source(source_id)
