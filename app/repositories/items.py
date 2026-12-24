from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Item, Source


class ItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def bulk_add(self, items: list[Item]) -> list[Item]:
        if not items:
            return []
        self.session.add_all(items)
        await self.session.flush()
        return items

    def _filter_conditions(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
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
        return conditions

    async def list_items(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Item], int]:
        conditions = self._filter_conditions(run_id=run_id, source_id=source_id, q=q)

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
    ) -> list[tuple[Item, str, str]]:
        conditions = self._filter_conditions(run_id=run_id, source_id=source_id, q=q)
        stmt = (
            select(Item, Source.key, Source.name)
            .join(Source, Item.source_id == Source.id)
            .where(*conditions)
            .order_by(Item.id)
        )
        result = await self.session.execute(stmt)
        return [(row[0], row[1], row[2]) for row in result.all()]
