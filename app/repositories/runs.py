from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.db.enums import RunStatus
from app.db.models import CrawlRun


class RunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        trigger: str = "manual",
        params: dict[str, Any] | None = None,
        kind: str = "crawl",
    ) -> CrawlRun:
        run = CrawlRun(
            kind=kind,
            status=RunStatus.QUEUED.value,
            trigger=trigger,
            params=params or {},
        )
        self.session.add(run)
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def get(self, run_id: int) -> CrawlRun | None:
        return await self.session.get(CrawlRun, run_id)

    async def list(self, limit: int, offset: int) -> tuple[list[CrawlRun], int]:
        total = (
            await self.session.execute(select(func.count()).select_from(CrawlRun))
        ).scalar_one()
        result = await self.session.execute(
            select(CrawlRun).order_by(CrawlRun.id.desc()).offset(offset).limit(limit)
        )
        return list(result.scalars().all()), int(total)

    async def mark_running(self, run_id: int) -> CrawlRun | None:
        run = await self.get(run_id)
        if run is None:
            return None
        run.status = RunStatus.RUNNING.value
        run.started_at = run.started_at or utcnow()
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def finish(
        self,
        run_id: int,
        status: RunStatus,
        *,
        error_message: str | None = None,
    ) -> CrawlRun | None:
        run = await self.get(run_id)
        if run is None:
            return None
        run.status = status.value
        run.finished_at = utcnow()
        if error_message is not None:
            run.error_message = error_message
        await self.session.commit()
        await self.session.refresh(run)
        return run

    async def add_stats(
        self,
        run_id: int,
        *,
        pages: int = 0,
        items: int = 0,
        errors: int = 0,
    ) -> None:
        if not (pages or items or errors):
            return
        await self.session.execute(
            update(CrawlRun)
            .where(CrawlRun.id == run_id)
            .values(
                pages_processed=CrawlRun.pages_processed + pages,
                items_found=CrawlRun.items_found + items,
                errors_count=CrawlRun.errors_count + errors,
            )
        )
        await self.session.commit()

    async def request_cancel(self, run_id: int) -> tuple[CrawlRun | None, bool]:
        run = await self.get(run_id)
        if run is None:
            return None, False
        if run.status in {RunStatus.QUEUED.value, RunStatus.RUNNING.value}:
            run.cancel_requested = True
            await self.session.commit()
            await self.session.refresh(run)
            return run, True
        return run, False

    async def is_cancel_requested(self, run_id: int) -> bool:
        value = (
            await self.session.execute(
                select(CrawlRun.cancel_requested).where(CrawlRun.id == run_id)
            )
        ).scalar_one_or_none()
        return bool(value)
