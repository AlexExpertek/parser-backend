from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import RunLog


class LogRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, run_id: int, level: str, message: str) -> RunLog:
        log = RunLog(run_id=run_id, level=level, message=message)
        self.session.add(log)
        await self.session.commit()
        await self.session.refresh(log)
        return log

    async def list_by_run(self, run_id: int, limit: int = 200) -> list[RunLog]:
        result = await self.session.execute(
            select(RunLog).where(RunLog.run_id == run_id).order_by(RunLog.id.desc()).limit(limit)
        )
        return list(reversed(result.scalars().all()))
