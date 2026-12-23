from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.repositories.items import ItemRepository
from app.schemas.item import ItemListResponse, ItemResponse

router = APIRouter(prefix="/items", tags=["items"])


@router.get("", response_model=ItemListResponse)
async def list_items(
    run_id: int | None = Query(None),
    source_id: int | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> ItemListResponse:
    items, total = await ItemRepository(session).list_items(
        run_id=run_id,
        source_id=source_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    return ItemListResponse(
        items=[ItemResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )
