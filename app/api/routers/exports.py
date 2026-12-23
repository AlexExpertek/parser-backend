from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.repositories.runs import RunRepository
from app.services.export_service import ExportService

router = APIRouter(tags=["exports"])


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
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
