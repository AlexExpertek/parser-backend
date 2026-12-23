from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Page


class PageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, page: Page) -> Page:
        self.session.add(page)
        await self.session.flush()
        return page
