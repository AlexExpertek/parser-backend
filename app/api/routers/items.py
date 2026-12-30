from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.repositories.items import ItemRepository
from app.schemas.item import (
    ItemIndustriesUpdateRequest,
    ItemListResponse,
    ItemResponse,
    ItemSortField,
)
from app.services.industry_service import (
    IndustryService,
    ItemNotFoundError,
    UnknownIndustryError,
)

router = APIRouter(prefix="/items", tags=["items"])


@router.get("", response_model=ItemListResponse)
async def list_items(
    run_id: int | None = Query(None),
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


@router.put("/{item_id}/industries", response_model=ItemResponse)
async def update_item_industries(
    item_id: int,
    payload: ItemIndustriesUpdateRequest,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> ItemResponse:
    try:
        item = await IndustryService(session).set_item_industries(item_id, payload.industry_ids)
    except ItemNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnknownIndustryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return ItemResponse.model_validate(item)
