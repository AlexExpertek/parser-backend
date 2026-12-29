from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_arq_pool, get_current_user, get_redis
from app.core.config import Settings, get_settings
from app.db.models import CrawlRun, User
from app.db.session import get_session
from app.repositories.items import ItemRepository
from app.repositories.logs import LogRepository
from app.repositories.runs import RunRepository
from app.schemas.item import ItemListResponse, ItemResponse, ItemSortField
from app.schemas.run import (
    RunCreateRequest,
    RunListResponse,
    RunLogListResponse,
    RunLogResponse,
    RunResponse,
)
from app.services.run_service import EnqueueError, RunService

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("", response_model=RunResponse, status_code=status.HTTP_201_CREATED)
async def create_run(
    payload: RunCreateRequest | None = None,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    arq_pool=Depends(get_arq_pool),
    redis: Redis = Depends(get_redis),
    _: User = Depends(get_current_user),
) -> CrawlRun:
    service = RunService(session, settings, arq_pool=arq_pool, redis=redis)
    try:
        return await service.create_run(
            trigger="manual",
            source_keys=payload.source_keys if payload else None,
            search_config=payload.search_config if payload else None,
            kind=payload.kind if payload else "crawl",
            company_search=(
                payload.company_search.model_dump()
                if payload and payload.company_search
                else None
            ),
        )
    except EnqueueError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Task queue is unavailable: {exc}",
        ) from exc


@router.get("", response_model=RunListResponse)
async def list_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> RunListResponse:
    runs, total = await RunRepository(session).list(limit=limit, offset=offset)
    return RunListResponse(
        items=[RunResponse.model_validate(run) for run in runs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{run_id}", response_model=RunResponse)
async def get_run(
    run_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> CrawlRun:
    run = await RunRepository(session).get(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return run


@router.post("/{run_id}/cancel", response_model=RunResponse)
async def cancel_run(
    run_id: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    redis: Redis = Depends(get_redis),
    _: User = Depends(get_current_user),
) -> CrawlRun:
    service = RunService(session, settings, redis=redis)
    run = await service.cancel_run(run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    return run


@router.get("/{run_id}/logs", response_model=RunLogListResponse)
async def get_run_logs(
    run_id: int,
    limit: int = Query(200, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> RunLogListResponse:
    runs = RunRepository(session)
    if await runs.get(run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    logs = await LogRepository(session).list_by_run(run_id, limit=limit)
    return RunLogListResponse(
        items=[RunLogResponse.model_validate(log) for log in logs],
        total=len(logs),
    )


@router.get("/{run_id}/items", response_model=ItemListResponse)
async def get_run_items(
    run_id: int,
    source_id: int | None = Query(None),
    q: str | None = Query(None),
    industry_id: int | None = Query(None),
    sort_by: ItemSortField | None = Query(None),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> ItemListResponse:
    if await RunRepository(session).get(run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    items, total = await ItemRepository(session).list_items(
        run_id=run_id,
        source_id=source_id,
        q=q,
        industry_id=industry_id,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return ItemListResponse(
        items=[ItemResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
