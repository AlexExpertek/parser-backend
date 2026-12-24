from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.models import SearchSetting, User
from app.db.session import get_session
from app.parser.config import KeywordConfig
from app.schemas.search_settings import (
    SearchSettingsHistoryResponse,
    SearchSettingsPreviewRequest,
    SearchSettingsPreviewResponse,
    SearchSettingsResponse,
    SearchSettingsSaveRequest,
)
from app.services.search_settings_service import SearchSettingsService

router = APIRouter(prefix="/search-settings", tags=["search-settings"])


def _to_response(setting: SearchSetting) -> SearchSettingsResponse:
    return SearchSettingsResponse(
        id=setting.id,
        version=setting.version,
        config=KeywordConfig.model_validate(setting.config),
        comment=setting.comment,
        created_by=setting.created_by,
        created_at=setting.created_at,
        is_active=setting.is_active,
    )


@router.get("", response_model=SearchSettingsResponse)
async def get_search_settings(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: User = Depends(get_current_user),
) -> SearchSettingsResponse:
    service = SearchSettingsService(session, settings)
    active = await service.ensure_active()
    return _to_response(active)


@router.put("", response_model=SearchSettingsResponse)
async def save_search_settings(
    payload: SearchSettingsSaveRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> SearchSettingsResponse:
    service = SearchSettingsService(session, settings)
    created = await service.save(payload.config, payload.comment, current_user.username)
    return _to_response(created)


@router.get("/history", response_model=SearchSettingsHistoryResponse)
async def history_search_settings(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: User = Depends(get_current_user),
) -> SearchSettingsHistoryResponse:
    service = SearchSettingsService(session, settings)
    items, total = await service.list_versions(limit=limit, offset=offset)
    return SearchSettingsHistoryResponse(items=[_to_response(item) for item in items], total=total)


@router.post("/{version}/restore", response_model=SearchSettingsResponse)
async def restore_search_settings(
    version: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> SearchSettingsResponse:
    service = SearchSettingsService(session, settings)
    restored = await service.restore(version, current_user.username)
    if restored is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")
    return _to_response(restored)


@router.post("/preview", response_model=SearchSettingsPreviewResponse)
async def preview_search_settings(
    payload: SearchSettingsPreviewRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: User = Depends(get_current_user),
) -> SearchSettingsPreviewResponse:
    service = SearchSettingsService(session, settings)
    result = await service.preview(
        config=payload.config,
        name=payload.name,
        description=payload.description,
        characteristics=payload.characteristics,
    )
    return SearchSettingsPreviewResponse(
        keywords=result.keywords,
        score=result.score,
        matched=bool(result.keywords),
    )
