from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.repositories.runs import RunRepository
from app.schemas.item import ItemSortField
from app.services.export_service import ExportService, export_content_disposition

router = APIRouter(tags=["exports"])


@router.get("/items/export")
async def export_items(
    run_id: int | None = Query(None),
    source_id: int | None = Query(None),
    q: str | None = Query(None),
    industry_id: int | None = Query(None),
    sort_by: ItemSortField | None = Query(None),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> Response:
    payload, filename, media_type = await ExportService(session).build_items(
        format,
        run_id=run_id,
        source_id=source_id,
        q=q,
        industry_id=industry_id,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": export_content_disposition(filename, "products")},
    )


@router.get("/contacts/export")
async def export_contacts(
    run_id: int | None = Query(None),
    company_id: int | None = Query(None),
    q: str | None = Query(None),
    source_type: str | None = Query(None),
    email_only: bool = Query(False),
    industry_id: int | None = Query(None),
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> Response:
    payload, filename, media_type = await ExportService(session).build_contacts(
        format,
        run_id=run_id,
        company_id=company_id,
        q=q,
        source_type=source_type,
        email_only=email_only,
        industry_id=industry_id,
    )
    return Response(
        content=payload,
        media_type=media_type,
        headers={"Content-Disposition": export_content_disposition(filename, "contacts")},
    )


@router.get("/runs/{run_id}/export")
async def export_run(
    run_id: int,
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> Response:
    if await RunRepository(session).get(run_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    payload, filename, media_type = await ExportService(session).build(run_id, format)
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": export_content_disposition(
                filename, f"run_{run_id}"
            )
        },
    )
