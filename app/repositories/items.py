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

    def _order_by(self, sort_by: str, sort_order: str) -> list[Any]:
        ascending = sort_order == "asc"
        if sort_by == "name":
            expression: Any = func.lower(Item.name)
        elif sort_by == "article":
            expression = func.lower(Item.article)
        elif sort_by == "contacts":
            expression = func.lower(func.coalesce(Item.email, Item.phone, ""))
        elif sort_by == "source":
            source_name = (
                select(Source.name).where(Source.id == Item.source_id).scalar_subquery()
            )
            expression = func.lower(source_name)
        elif sort_by == "keywords":
            first_keyword = Item.keywords[0].astext
            expression = func.lower(func.coalesce(first_keyword, ""))
        elif sort_by == "industries":
            first_industry = (
                select(Industry.name)
                .select_from(ItemIndustry)
                .join(Industry, Industry.id == ItemIndustry.industry_id)
                .where(ItemIndustry.item_id == Item.id)
                .correlate(Item)
                .order_by(Industry.name)
                .limit(1)
                .scalar_subquery()
            )
            expression = func.lower(func.coalesce(first_industry, ""))
        elif sort_by == "created_at":
            expression = Item.created_at
        else:
            expression = Item.id
        primary = expression.asc() if ascending else expression.desc()
        if sort_by in ("name", "article"):
            primary = primary.nulls_last()
        tie_breaker = Item.id.asc() if ascending else Item.id.desc()
        return [primary, tie_breaker]

    async def list_items(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
        sort_by: str | None = None,
        sort_order: str = "desc",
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
        stmt = select(Item).where(*conditions)
        if sort_by is None:
            stmt = stmt.order_by(Item.id.desc())
        else:
            stmt = stmt.order_by(*self._order_by(sort_by, sort_order))
        stmt = stmt.offset(offset).limit(limit)
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, int(total)

    async def export_rows(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
        sort_by: str | None = None,
        sort_order: str = "desc",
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
        )
        if sort_by is None:
            stmt = stmt.order_by(Item.id)
        else:
            stmt = stmt.order_by(*self._order_by(sort_by, sort_order))
        result = await self.session.execute(stmt)
        return [(row[0], row[1], row[2]) for row in result.all()]
