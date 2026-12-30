from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Company, Item, Mailing, MailingAttachment

ICU_COLLATION = "und-x-icu"

SORT_COLUMNS: dict[str, Any] = {
    "created_at": Mailing.created_at,
    "id": Mailing.id,
    "title": func.lower(Mailing.title.collate(ICU_COLLATION)),
    "status": Mailing.status,
    "created_by": func.lower(Mailing.created_by.collate(ICU_COLLATION)),
    "sent_count": Mailing.sent_count,
    "recipients_count": Mailing.recipients_count,
}


def _contains_text(column: Any, term: str) -> Any:
    pattern = f"%{term.strip().lower()}%"
    return func.lower(column.collate(ICU_COLLATION)).like(pattern)


class MailingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_mailings(
        self,
        *,
        limit: int | None = 20,
        offset: int = 0,
        q: str | None = None,
        status: str | None = None,
        content: str | None = None,
        created_by: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[Mailing], int]:
        conditions: list[Any] = []
        if q and q.strip():
            conditions.append(
                or_(
                    _contains_text(Mailing.title, q),
                    _contains_text(Mailing.subject, q),
                )
            )
        if status:
            conditions.append(Mailing.status == status)
        if content == "products":
            conditions.append(Mailing.items.any())
        elif content == "companies":
            conditions.append(Mailing.companies.any())
        elif content == "both":
            conditions.append(Mailing.items.any())
            conditions.append(Mailing.companies.any())
        if created_by:
            conditions.append(Mailing.created_by == created_by)
        if date_from is not None:
            conditions.append(
                Mailing.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC)
            )
        if date_to is not None:
            next_day = date_to + timedelta(days=1)
            conditions.append(
                Mailing.created_at < datetime.combine(next_day, time.min, tzinfo=UTC)
            )

        sort_column = SORT_COLUMNS.get(sort_by, Mailing.created_at)
        ordering = sort_column.asc() if sort_order == "asc" else sort_column.desc()
        tie_breaker = Mailing.id.asc() if sort_order == "asc" else Mailing.id.desc()

        count_stmt = select(func.count()).select_from(Mailing).where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            select(Mailing)
            .where(*conditions)
            .options(
                selectinload(Mailing.items),
                selectinload(Mailing.companies),
                selectinload(Mailing.attachments),
            )
            .order_by(ordering, tie_breaker)
        )
        if limit is not None:
            stmt = stmt.offset(offset).limit(limit)
        rows = list((await self.session.scalars(stmt)).all())
        return rows, total

    async def get(self, mailing_id: int, *, with_details: bool = True) -> Mailing | None:
        stmt = select(Mailing).where(Mailing.id == mailing_id)
        if with_details:
            stmt = stmt.options(
                selectinload(Mailing.recipients),
                selectinload(Mailing.items),
                selectinload(Mailing.companies),
                selectinload(Mailing.attachments),
                selectinload(Mailing.logs),
            )
        else:
            stmt = stmt.options(
                selectinload(Mailing.items),
                selectinload(Mailing.companies),
                selectinload(Mailing.attachments),
            )
        return await self.session.scalar(stmt)

    async def get_attachments_by_ids(
        self, attachment_ids: list[int]
    ) -> list[MailingAttachment]:
        if not attachment_ids:
            return []
        stmt = select(MailingAttachment).where(MailingAttachment.id.in_(attachment_ids))
        return list((await self.session.scalars(stmt)).all())

    async def get_items_by_ids(self, item_ids: list[int]) -> list[Item]:
        if not item_ids:
            return []
        stmt = select(Item).where(Item.id.in_(item_ids))
        return list((await self.session.scalars(stmt)).all())

    async def get_companies_by_ids(self, company_ids: list[int]) -> list[Company]:
        if not company_ids:
            return []
        stmt = select(Company).where(Company.id.in_(company_ids))
        return list((await self.session.scalars(stmt)).all())

    async def commit(self) -> None:
        await self.session.commit()
