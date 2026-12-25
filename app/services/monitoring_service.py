from datetime import datetime, timedelta
from typing import Any, Literal

from redis.asyncio import Redis
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.db.models import Company, CrawlRun, Item, Mailing, RunLog, Source
from app.schemas.monitoring import (
    MonitoringActiveTask,
    MonitoringCheck,
    MonitoringLogEntry,
    MonitoringOverviewResponse,
    MonitoringPeriodStats,
    MonitoringSourceProblem,
    MonitoringSources,
    MonitoringSystem,
    MonitoringVolumes,
)

ACTIVE_STATUSES = ("queued", "running")
STALE_AFTER = timedelta(minutes=15)
ARQ_QUEUE_KEY = "arq:queue"
ARQ_HEALTH_KEY = "arq:queue:health-check"


class MonitoringService:
    def __init__(self, session: AsyncSession, redis: Redis) -> None:
        self.session = session
        self.redis = redis

    async def overview(self) -> MonitoringOverviewResponse:
        now = utcnow()
        since_24h = now - timedelta(hours=24)
        since_7d = now - timedelta(days=7)
        return MonitoringOverviewResponse(
            generated_at=now,
            system=await self._system(),
            active_tasks=await self._active_tasks(now),
            stats_24h=await self._period_stats(since_24h),
            stats_7d=await self._period_stats(since_7d),
            recent_errors=await self._recent_errors(),
            volumes=await self._volumes(since_24h, since_7d),
            sources=await self._sources(now, since_7d),
        )

    async def _system(self) -> MonitoringSystem:
        checks: list[MonitoringCheck] = [
            MonitoringCheck(key="api", name="API", status="ok"),
        ]
        try:
            await self.session.execute(text("SELECT 1"))
            checks.append(MonitoringCheck(key="database", name="PostgreSQL", status="ok"))
        except Exception as exc:
            checks.append(
                MonitoringCheck(
                    key="database",
                    name="PostgreSQL",
                    status="error",
                    detail=str(exc)[:200],
                )
            )

        queue_size = 0
        redis_ok = False
        try:
            await self.redis.ping()
            redis_ok = True
            checks.append(MonitoringCheck(key="redis", name="Redis", status="ok"))
        except Exception as exc:
            checks.append(
                MonitoringCheck(
                    key="redis",
                    name="Redis",
                    status="error",
                    detail=str(exc)[:200],
                )
            )

        if not redis_ok:
            checks.append(
                MonitoringCheck(
                    key="worker",
                    name="ARQ worker",
                    status="error",
                    detail="Redis недоступен",
                )
            )
        else:
            try:
                queue_size = int(await self.redis.zcard(ARQ_QUEUE_KEY))
            except Exception:
                queue_size = 0
            try:
                raw_health = await self.redis.get(ARQ_HEALTH_KEY)
                if raw_health is None:
                    checks.append(
                        MonitoringCheck(
                            key="worker",
                            name="ARQ worker",
                            status="error",
                            detail="Нет данных health-check",
                        )
                    )
                else:
                    health_text = (
                        raw_health.decode("utf-8")
                        if isinstance(raw_health, bytes)
                        else str(raw_health)
                    )
                    checks.append(
                        MonitoringCheck(
                            key="worker",
                            name="ARQ worker",
                            status="ok",
                            detail=health_text,
                        )
                    )
            except Exception as exc:
                checks.append(
                    MonitoringCheck(
                        key="worker",
                        name="ARQ worker",
                        status="error",
                        detail=str(exc)[:200],
                    )
                )

        overall: Literal["ok", "degraded"] = (
            "ok" if all(check.status == "ok" for check in checks) else "degraded"
        )
        return MonitoringSystem(status=overall, checks=checks, queue_size=queue_size)

    async def _active_tasks(self, now: datetime) -> list[MonitoringActiveTask]:
        runs = list(
            (
                await self.session.scalars(
                    select(CrawlRun)
                    .where(CrawlRun.status.in_(ACTIVE_STATUSES))
                    .order_by(CrawlRun.id.desc())
                    .limit(50)
                )
            ).all()
        )
        if not runs:
            return []
        run_ids = [run.id for run in runs]
        log_rows = (
            await self.session.execute(
                select(RunLog.run_id, func.max(RunLog.created_at))
                .where(RunLog.run_id.in_(run_ids))
                .group_by(RunLog.run_id)
            )
        ).all()
        last_logs = {int(run_id): last_at for run_id, last_at in log_rows}
        tasks: list[MonitoringActiveTask] = []
        for run in runs:
            last_log_at = last_logs.get(run.id)
            reference = last_log_at or run.started_at or run.created_at
            stale = (
                run.status == "running"
                and reference is not None
                and (now - reference) > STALE_AFTER
            )
            tasks.append(
                MonitoringActiveTask(
                    id=run.id,
                    kind=run.kind,
                    status=run.status,
                    trigger=run.trigger,
                    pages_processed=run.pages_processed,
                    items_found=run.items_found,
                    errors_count=run.errors_count,
                    created_at=run.created_at,
                    started_at=run.started_at,
                    last_log_at=last_log_at,
                    stale=stale,
                )
            )
        return tasks

    async def _period_stats(self, since: datetime) -> MonitoringPeriodStats:
        rows = (
            await self.session.execute(
                select(
                    CrawlRun.status,
                    func.count(CrawlRun.id),
                    func.coalesce(func.sum(CrawlRun.pages_processed), 0),
                    func.coalesce(func.sum(CrawlRun.items_found), 0),
                    func.coalesce(func.sum(CrawlRun.errors_count), 0),
                )
                .where(CrawlRun.created_at >= since)
                .group_by(CrawlRun.status)
            )
        ).all()
        counts: dict[str, int] = {}
        pages_processed = 0
        items_found = 0
        errors_count = 0
        for status, count, pages, items, errors in rows:
            counts[str(status)] = int(count)
            pages_processed += int(pages or 0)
            items_found += int(items or 0)
            errors_count += int(errors or 0)
        avg_raw = await self.session.scalar(
            select(func.avg(func.extract("epoch", CrawlRun.finished_at - CrawlRun.started_at)))
            .where(CrawlRun.created_at >= since)
            .where(CrawlRun.started_at.is_not(None))
            .where(CrawlRun.finished_at.is_not(None))
        )
        return MonitoringPeriodStats(
            runs_total=sum(counts.values()),
            runs_completed=counts.get("completed", 0),
            runs_failed=counts.get("failed", 0),
            runs_cancelled=counts.get("cancelled", 0),
            runs_active=counts.get("queued", 0) + counts.get("running", 0),
            pages_processed=pages_processed,
            items_found=items_found,
            errors_count=errors_count,
            avg_duration_seconds=round(float(avg_raw), 1) if avg_raw is not None else None,
        )

    async def _recent_errors(self) -> list[MonitoringLogEntry]:
        rows = list(
            (
                await self.session.scalars(
                    select(RunLog)
                    .where(RunLog.level.in_(("warning", "error")))
                    .order_by(RunLog.created_at.desc(), RunLog.id.desc())
                    .limit(30)
                )
            ).all()
        )
        return [
            MonitoringLogEntry(
                id=row.id,
                run_id=row.run_id,
                level=row.level,
                message=row.message,
                created_at=row.created_at,
            )
            for row in rows
        ]

    async def _count(self, model: Any, since: datetime | None = None) -> int:
        statement = select(func.count()).select_from(model)
        if since is not None:
            statement = statement.where(model.created_at >= since)
        value = await self.session.scalar(statement)
        return int(value or 0)

    async def _volumes(self, since_24h: datetime, since_7d: datetime) -> MonitoringVolumes:
        mailing_rows = (
            await self.session.execute(
                select(Mailing.status, func.count(Mailing.id)).group_by(Mailing.status)
            )
        ).all()
        mailings_by_status = {str(status): int(count) for status, count in mailing_rows}
        mailings_errors = int(
            await self.session.scalar(
                select(func.count(Mailing.id)).where(Mailing.error_count > 0)
            )
            or 0
        )
        return MonitoringVolumes(
            items_total=await self._count(Item),
            items_24h=await self._count(Item, since_24h),
            items_7d=await self._count(Item, since_7d),
            companies_total=await self._count(Company),
            companies_24h=await self._count(Company, since_24h),
            companies_7d=await self._count(Company, since_7d),
            mailings_total=sum(mailings_by_status.values()),
            mailings_draft=mailings_by_status.get("draft", 0),
            mailings_sent=mailings_by_status.get("completed", 0),
            mailings_errors=mailings_errors,
        )

    async def _sources(self, now: datetime, since_7d: datetime) -> MonitoringSources:
        rows = (
            await self.session.execute(
                select(
                    Source,
                    func.count(Item.id),
                    func.count(Item.id).filter(Item.created_at >= since_7d),
                    func.max(Item.created_at),
                )
                .outerjoin(Item, Item.source_id == Source.id)
                .group_by(Source.id)
                .order_by(Source.name)
            )
        ).all()
        problems: list[MonitoringSourceProblem] = []
        enabled = 0
        for source, items_total, items_7d, last_item_at in rows:
            if source.enabled:
                enabled += 1
            if source.enabled and int(items_7d or 0) == 0:
                problems.append(
                    MonitoringSourceProblem(
                        id=source.id,
                        key=source.key,
                        name=source.name,
                        items_total=int(items_total or 0),
                        last_item_at=last_item_at,
                    )
                )
        problems.sort(
            key=lambda item: (
                item.last_item_at is not None,
                item.last_item_at or now,
            )
        )
        return MonitoringSources(
            total=len(rows),
            enabled=enabled,
            without_items_7d=problems[:10],
        )
