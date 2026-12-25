from typing import Any

from sqlalchemy import false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Industry, Item, ItemIndustry, Source
from app.repositories.industries import IndustryRepository


class ItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def bulk_add(self, items: list[Item]) -> list[Item]:
        if not items:
            return []
        self.session.add_all(items)
        await self.session.flush()
        return items

    async def bulk_add_industry_links(self, links: list[ItemIndustry]) -> None:
        if not links:
            return
        self.session.add_all(links)
        await self.session.flush()

    async def _filter_conditions(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
    ) -> list[Any]:
        conditions: list[Any] = []
        if run_id is not None:
            conditions.append(Item.run_id == run_id)
        if source_id is not None:
            conditions.append(Item.source_id == source_id)
        if q and q.strip():
            pattern = f"%{q.strip()}%"
            conditions.append(
                or_(
                    Item.name.ilike(pattern),
                    Item.description.ilike(pattern),
                    Item.article.ilike(pattern),
                    Item.email.ilike(pattern),
                    Item.url.ilike(pattern),
                )
            )
        if industry_id is not None:
            subtree_ids = await IndustryRepository(self.session).subtree_ids(industry_id)
            if subtree_ids:
                conditions.append(Item.industries.any(Industry.id.in_(subtree_ids)))
            else:
                conditions.append(false())
        return conditions

    async def list_items(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Item], int]:
        conditions = await self._filter_conditions(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
        )

        count_stmt = select(func.count()).select_from(Item).where(*conditions)
        total = (await self.session.execute(count_stmt)).scalar_one()
        stmt = select(Item).where(*conditions).order_by(Item.id.desc()).offset(offset).limit(limit)
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, int(total)

    async def export_rows(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
    ) -> list[tuple[Item, str, str]]:
        conditions = await self._filter_conditions(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
        )
        stmt = (
            select(Item, Source.key, Source.name)
            .join(Source, Item.source_id == Source.id)
            .where(*conditions)
            .order_by(Item.id)
        )
        result = await self.session.execute(stmt)
        return [(row[0], row[1], row[2]) for row in result.all()]
