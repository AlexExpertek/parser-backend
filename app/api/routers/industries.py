from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.schemas.industry import (
    IndustryCreateRequest,
    IndustryResponse,
    IndustryUpdateRequest,
)
from app.services.industry_service import (
    IndustryConflictError,
    IndustryNotFoundError,
    IndustryService,
)

router = APIRouter(prefix="/industries", tags=["industries"])


@router.get("", response_model=list[IndustryResponse])
async def list_industries(
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> list[IndustryResponse]:
    return await IndustryService(session).list_tree()


@router.get("/{industry_id}", response_model=IndustryResponse)
async def get_industry(
    industry_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> IndustryResponse:
    try:
        return await IndustryService(session).get_tree_node(industry_id)
    except IndustryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post("", response_model=IndustryResponse, status_code=status.HTTP_201_CREATED)
async def create_industry(
    payload: IndustryCreateRequest,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> IndustryResponse:
    try:
        return await IndustryService(session).create(payload)
    except IndustryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IndustryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.put("/{industry_id}", response_model=IndustryResponse)
async def update_industry(
    industry_id: int,
    payload: IndustryUpdateRequest,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> IndustryResponse:
    try:
        return await IndustryService(session).update(industry_id, payload)
    except IndustryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IndustryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.delete("/{industry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_industry(
    industry_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> Response:
    try:
        await IndustryService(session).delete(industry_id)
    except IndustryNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except IndustryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
