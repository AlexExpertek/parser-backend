from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Item, Mailing


class MailingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_mailings(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        status: str | None = None,
    ) -> tuple[list[Mailing], int]:
        conditions = []
        if status:
            conditions.append(Mailing.status == status)
        count_stmt = select(func.count()).select_from(Mailing).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(Mailing)
            .where(*conditions)
            .options(selectinload(Mailing.items))
            .order_by(Mailing.id.desc())
            .offset(offset)
            .limit(limit)
        )
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def get(self, mailing_id: int, *, with_details: bool = True) -> Mailing | None:
        stmt = select(Mailing).where(Mailing.id == mailing_id)
        if with_details:
            stmt = stmt.options(
                selectinload(Mailing.recipients),
                selectinload(Mailing.items),
                selectinload(Mailing.logs),
            )
        else:
            stmt = stmt.options(selectinload(Mailing.items))
        return await self.session.scalar(stmt)

    async def get_items_by_ids(self, item_ids: list[int]) -> list[Item]:
        if not item_ids:
            return []
        stmt = select(Item).where(Item.id.in_(item_ids))
        return list((await self.session.scalars(stmt)).all())

    async def commit(self) -> None:
        await self.session.commit()
