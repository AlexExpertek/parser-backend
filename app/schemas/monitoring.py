from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class MonitoringCheck(BaseModel):
    key: str
    name: str
    status: Literal["ok", "error"]
    detail: str | None = None


class MonitoringSystem(BaseModel):
    status: Literal["ok", "degraded"]
    checks: list[MonitoringCheck]
    queue_size: int


class MonitoringPeriodStats(BaseModel):
    runs_total: int
    runs_completed: int
    runs_failed: int
    runs_cancelled: int
    runs_active: int
    pages_processed: int
    items_found: int
    errors_count: int
    avg_duration_seconds: float | None = None


class MonitoringActiveTask(BaseModel):
    id: int
    kind: str
    status: str
    trigger: str
    pages_processed: int
    items_found: int
    errors_count: int
    created_at: datetime
    started_at: datetime | None = None
    last_log_at: datetime | None = None
    stale: bool = False


class MonitoringLogEntry(BaseModel):
    id: int
    run_id: int
    level: str
    message: str
    created_at: datetime


class MonitoringVolumes(BaseModel):
    items_total: int
    items_24h: int
    items_7d: int
    companies_total: int
    companies_24h: int
    companies_7d: int
    mailings_total: int
    mailings_draft: int
    mailings_sent: int
    mailings_errors: int


class MonitoringSourceProblem(BaseModel):
    id: int
    key: str
    name: str
    items_total: int
    last_item_at: datetime | None = None


class MonitoringSources(BaseModel):
    total: int
    enabled: int
    without_items_7d: list[MonitoringSourceProblem]


class MonitoringOverviewResponse(BaseModel):
    generated_at: datetime
    system: MonitoringSystem
    active_tasks: list[MonitoringActiveTask]
    stats_24h: MonitoringPeriodStats
    stats_7d: MonitoringPeriodStats
    recent_errors: list[MonitoringLogEntry]
    volumes: MonitoringVolumes
    sources: MonitoringSources
