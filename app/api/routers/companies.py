from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_session
from app.schemas.company import CompanyListResponse, CompanyResponse
from app.schemas.source import SourceResponse
from app.services.checko import (
    CheckoApiError,
    CheckoClient,
    CheckoConfigError,
    CheckoQuotaError,
)
from app.services.company_service import (
    CompanyNotFoundError,
    CompanyService,
    CompanyWebsiteMissingError,
)

router = APIRouter(prefix="/companies", tags=["companies"])


@router.get("", response_model=CompanyListResponse)
async def list_companies(
    q: str | None = Query(None),
    region: str | None = Query(None),
    has_website: bool | None = Query(None),
    run_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> CompanyListResponse:
    items, total = await CompanyService(session).list(
        q=q,
        region=region,
        has_website=has_website,
        run_id=run_id,
        limit=limit,
        offset=offset,
    )
    return CompanyListResponse(
        items=[CompanyResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{company_id}", response_model=CompanyResponse)
async def get_company(
    company_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> CompanyResponse:
    try:
        company = await CompanyService(session).get(company_id)
    except CompanyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return CompanyResponse.model_validate(company)


@router.post("/{company_id}/enrich", response_model=CompanyResponse)
async def enrich_company(
    company_id: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    redis: Redis = Depends(get_redis),
    _: User = Depends(get_current_user),
) -> CompanyResponse:
    checko = CheckoClient(settings, redis)
    try:
        company = await CompanyService(session).enrich_from_checko(company_id, checko)
    except CompanyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CheckoConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except CheckoQuotaError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except CheckoApiError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    finally:
        await checko.close()
    return CompanyResponse.model_validate(company)


@router.post(
    "/{company_id}/source", response_model=SourceResponse, status_code=status.HTTP_201_CREATED
)
async def create_company_source(
    company_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> SourceResponse:
    try:
        source = await CompanyService(session).create_source(company_id)
    except CompanyNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except CompanyWebsiteMissingError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return SourceResponse.model_validate(source)
