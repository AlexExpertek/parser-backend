import logging
from collections.abc import Callable
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.enums import LogLevel, RunStatus
from app.repositories.logs import LogRepository
from app.repositories.runs import RunRepository
from app.services.checko import CheckoClient
from app.services.company_search_service import CompanySearchService
from app.services.event_bus import EventBus
from app.services.google_search import GoogleSearchClient
from app.services.pipeline_service import PipelineService

logger = logging.getLogger(__name__)


class FullRunService:
    def __init__(
        self,
        run_id: int,
        session_factory: async_sessionmaker[AsyncSession],
        redis: Redis,
        settings: Settings,
        checko_factory: Callable[[Settings, Redis | None], CheckoClient] = CheckoClient,
        google_factory: Callable[[Settings, Redis | None], GoogleSearchClient] = (
            GoogleSearchClient
        ),
    ) -> None:
        self.run_id = run_id
        self.session_factory = session_factory
        self.redis = redis
        self.settings = settings
        self.checko_factory = checko_factory
        self.google_factory = google_factory
        self.events = EventBus(redis)

    async def run(self) -> None:
        try:
            pipeline = PipelineService(
                run_id=self.run_id,
                session_factory=self.session_factory,
                redis=self.redis,
                settings=self.settings,
                finalize=False,
            )
            crawl_status = await pipeline.run()
            if crawl_status is RunStatus.CANCELLED:
                await self._finish(RunStatus.CANCELLED)
                return
            if crawl_status is RunStatus.FAILED:
                await self._finish(
                    RunStatus.FAILED,
                    error_message=pipeline.error_message or "Ошибка обхода источников",
                )
                return

            await self.events.publish(
                self.run_id,
                "stage",
                {
                    "stage": "company_search",
                    "source_key": "company_search",
                    "status": "started",
                },
            )
            company_search = CompanySearchService(
                run_id=self.run_id,
                session_factory=self.session_factory,
                redis=self.redis,
                settings=self.settings,
                checko_factory=self.checko_factory,
                google_factory=self.google_factory,
                finalize=False,
            )
            company_status = await company_search.run()
            if company_status is RunStatus.CANCELLED:
                await self._finish(RunStatus.CANCELLED)
                return
            if company_status is RunStatus.FAILED:
                await self._log(
                    LogLevel.WARNING,
                    f"Поиск компаний завершён с ошибками: {company_search.error_message}",
                )
            await self._finish(RunStatus.COMPLETED)
        except Exception as exc:
            logger.exception("Full run %s failed", self.run_id)
            await self._log(LogLevel.ERROR, f"Ошибка задачи: {exc}")
            await self._finish(RunStatus.FAILED, error_message=str(exc))

    async def _log(self, level: LogLevel | str, message: str) -> None:
        level_value = level.value if isinstance(level, LogLevel) else str(level)
        message = message[:2000]
        try:
            async with self.session_factory() as session:
                await LogRepository(session).add(self.run_id, level_value, message)
        except Exception:
            logger.exception("Failed to persist log for run %s", self.run_id)
        try:
            await self.events.publish(
                self.run_id,
                "log",
                {"level": level_value, "message": message},
            )
        except Exception:
            logger.warning("Failed to publish log event for run %s", self.run_id)

    async def _finish(
        self,
        status: RunStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"status": status.value}
        try:
            async with self.session_factory() as session:
                runs = RunRepository(session)
                await runs.finish(self.run_id, status, error_message=error_message)
                run = await runs.get(self.run_id)
                if run is not None:
                    payload["pages_processed"] = run.pages_processed
                    payload["items_found"] = run.items_found
                    payload["errors_count"] = run.errors_count
        except Exception:
            logger.exception("Failed to finish run %s", self.run_id)
        if error_message:
            payload["error_message"] = error_message
        try:
            await self.events.publish(self.run_id, "status", payload)
            if status in {RunStatus.COMPLETED, RunStatus.CANCELLED, RunStatus.FAILED}:
                await self.events.publish(self.run_id, "result", payload)
        except Exception:
            logger.warning("Failed to publish final events for run %s", self.run_id)
