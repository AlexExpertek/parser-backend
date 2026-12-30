from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SearchSetting

VERSION_LOCK_KEY = 727271


class SearchSettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_active(self) -> SearchSetting | None:
        result = await self.session.execute(
            select(SearchSetting)
            .where(SearchSetting.is_active.is_(True))
            .order_by(SearchSetting.version.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_by_version(self, version: int) -> SearchSetting | None:
        result = await self.session.execute(
            select(SearchSetting).where(SearchSetting.version == version)
        )
        return result.scalar_one_or_none()

    async def list_versions(
        self, limit: int = 50, offset: int = 0
    ) -> tuple[list[SearchSetting], int]:
        total = (
            await self.session.execute(select(func.count()).select_from(SearchSetting))
        ).scalar_one()
        result = await self.session.execute(
            select(SearchSetting)
            .order_by(SearchSetting.version.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars().all()), int(total)

    async def create_version(
        self,
        *,
        config: dict[str, Any],
        comment: str | None,
        created_by: str | None,
    ) -> SearchSetting:
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": VERSION_LOCK_KEY}
        )
        max_version = (
            await self.session.execute(
                select(func.coalesce(func.max(SearchSetting.version), 0))
            )
        ).scalar_one()
        await self.session.execute(
            update(SearchSetting).where(SearchSetting.is_active.is_(True)).values(is_active=False)
        )
        setting = SearchSetting(
            version=int(max_version) + 1,
            config=config,
            comment=comment,
            created_by=created_by,
            is_active=True,
        )
        self.session.add(setting)
        await self.session.commit()
        await self.session.refresh(setting)
        return setting
