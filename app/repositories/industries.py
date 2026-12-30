from typing import Any

from sqlalchemy import delete, exists, func, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Industry, Item, ItemIndustry
from app.schemas.industry import IndustryCreateRequest, IndustryUpdateRequest

ICU_COLLATION = "und-x-icu"
RECLASSIFY_LOCK_KEY = 727270


class IndustryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self) -> list[Industry]:
        stmt = select(Industry).order_by(
            func.lower(Industry.name.collate(ICU_COLLATION)),
            Industry.id,
        )
        return list((await self.session.scalars(stmt)).all())

    async def get(self, industry_id: int) -> Industry | None:
        return await self.session.get(Industry, industry_id)

    async def sibling_name_exists(
        self,
        name: str,
        parent_id: int | None,
        *,
        exclude_id: int | None = None,
    ) -> bool:
        conditions = [
            func.lower(Industry.name.collate(ICU_COLLATION)) == name.strip().lower()
        ]
        if parent_id is None:
            conditions.append(Industry.parent_id.is_(None))
        else:
            conditions.append(Industry.parent_id == parent_id)
        if exclude_id is not None:
            conditions.append(Industry.id != exclude_id)
        return bool(await self.session.scalar(select(exists().where(*conditions))))

    async def has_children(self, industry_id: int) -> bool:
        stmt = select(exists().where(Industry.parent_id == industry_id))
        return bool(await self.session.scalar(stmt))

    async def create(self, payload: IndustryCreateRequest) -> Industry:
        industry = Industry(
            parent_id=payload.parent_id,
            name=payload.name,
            description=payload.description,
            keywords=list(payload.keywords),
        )
        self.session.add(industry)
        await self.session.commit()
        await self.session.refresh(industry)
        return industry

    async def update(self, industry: Industry, payload: IndustryUpdateRequest) -> Industry:
        industry.parent_id = payload.parent_id
        industry.name = payload.name
        industry.description = payload.description
        industry.keywords = list(payload.keywords)
        await self.session.commit()
        await self.session.refresh(industry)
        return industry

    async def delete(self, industry: Industry) -> None:
        await self.session.delete(industry)
        await self.session.commit()

    async def list_item_links(self) -> list[tuple[int, int]]:
        stmt = select(ItemIndustry.industry_id, ItemIndustry.item_id)
        rows = (await self.session.execute(stmt)).all()
        return [(int(row[0]), int(row[1])) for row in rows]

    async def existing_ids(self, industry_ids: list[int]) -> set[int]:
        if not industry_ids:
            return set()
        stmt = select(Industry.id).where(Industry.id.in_(industry_ids))
        return {int(value) for value in (await self.session.scalars(stmt)).all()}

    async def get_item(self, item_id: int) -> Item | None:
        stmt = (
            select(Item)
            .where(Item.id == item_id)
            .options(selectinload(Item.industries))
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def set_item_industries(self, item_id: int, industry_ids: list[int]) -> None:
        await self.session.execute(delete(ItemIndustry).where(ItemIndustry.item_id == item_id))
        await self.session.execute(
            update(Item).where(Item.id == item_id).values(industries_manual=True)
        )
        seen: set[int] = set()
        for industry_id in industry_ids:
            if industry_id in seen:
                continue
            seen.add(industry_id)
            self.session.add(
                ItemIndustry(item_id=item_id, industry_id=industry_id, is_manual=True)
            )
        await self.session.commit()

    async def acquire_reclassify_lock(self) -> None:
        await self.session.execute(
            text("SELECT pg_advisory_lock(:key)"), {"key": RECLASSIFY_LOCK_KEY}
        )

    async def release_reclassify_lock(self) -> None:
        await self.session.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": RECLASSIFY_LOCK_KEY}
        )

    async def list_items_for_classification(
        self,
        *,
        after_id: int = 0,
        limit: int = 500,
    ) -> list[tuple[int, str | None, str | None, dict[str, Any]]]:
        stmt = (
            select(Item.id, Item.name, Item.description, Item.characteristics)
            .where(Item.industries_manual.is_(False), Item.id > after_id)
            .order_by(Item.id)
            .limit(limit)
        )
        rows = (await self.session.execute(stmt)).all()
        return [
            (int(row[0]), row[1], row[2], dict(row[3] or {}))
            for row in rows
        ]

    async def list_item_contexts_for_contacts(
        self, keys: list[tuple[int, str, str]]
    ) -> dict[tuple[int, str, str], tuple[str | None, str | None, dict[str, Any]]]:
        if not keys:
            return {}
        stmt = select(
            Item.run_id,
            Item.url,
            Item.name,
            Item.description,
            Item.characteristics,
        ).where(tuple_(Item.run_id, Item.url, Item.name).in_(keys))
        rows = (await self.session.execute(stmt)).all()
        result: dict[tuple[int, str, str], tuple[str | None, str | None, dict[str, Any]]] = {}
        for run_id, url, name, description, characteristics in rows:
            if run_id is None:
                continue
            result[(int(run_id), str(url), str(name))] = (
                name,
                description,
                dict(characteristics or {}),
            )
        return result

    async def sync_auto_links(self, mapping: dict[int, list[int]]) -> None:
        if not mapping:
            return
        item_ids = list(mapping.keys())
        existing_rows = (
            await self.session.execute(
                select(ItemIndustry.item_id, ItemIndustry.industry_id).where(
                    ItemIndustry.item_id.in_(item_ids),
                    ItemIndustry.is_manual.is_(False),
                )
            )
        ).all()
        existing: dict[int, set[int]] = {}
        for item_id, industry_id in existing_rows:
            existing.setdefault(int(item_id), set()).add(int(industry_id))

        for item_id, desired_ids in mapping.items():
            desired = set(desired_ids)
            current = existing.get(item_id, set())
            remove = current - desired
            add = desired - current
            if remove:
                await self.session.execute(
                    delete(ItemIndustry).where(
                        ItemIndustry.item_id == item_id,
                        ItemIndustry.industry_id.in_(remove),
                        ItemIndustry.is_manual.is_(False),
                    )
                )
            for industry_id in add:
                self.session.add(
                    ItemIndustry(item_id=item_id, industry_id=industry_id, is_manual=False)
                )
        await self.session.commit()

    async def subtree_ids(self, industry_id: int) -> set[int]:
        industries = await self.list_all()
        children: dict[int, list[int]] = {}
        for node in industries:
            if node.parent_id is not None:
                children.setdefault(node.parent_id, []).append(node.id)
        result: set[int] = set()
        stack = [industry_id]
        while stack:
            current = stack.pop()
            if current in result:
                continue
            result.add(current)
            stack.extend(children.get(current, []))
        return result
