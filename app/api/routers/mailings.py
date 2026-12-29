from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_session
from app.schemas.mailing import (
    BitrixRecipientResponse,
    MailingAttachmentResponse,
    MailingAttachmentUploadRequest,
    MailingCreateRequest,
    MailingDetailResponse,
    MailingListResponse,
    MailingResponse,
)
from app.services.mailing_service import (
    MailingConflictError,
    MailingDeliveryError,
    MailingNotFoundError,
    MailingService,
    MailingValidationError,
)

router = APIRouter(prefix="/mailings", tags=["mailings"])


@router.get("/recipients", response_model=list[BitrixRecipientResponse])
async def list_bitrix_recipients(
    _: User = Depends(get_current_user),
) -> list[BitrixRecipientResponse]:
    return [
        BitrixRecipientResponse.model_validate(contact)
        for contact in MailingService.list_bitrix_recipients()
    ]


@router.post(
    "/attachments",
    response_model=MailingAttachmentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_mailing_attachment(
    payload: MailingAttachmentUploadRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: User = Depends(get_current_user),
) -> MailingAttachmentResponse:
    try:
        attachment = await MailingService(session, settings).upload_attachment(payload)
    except MailingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    return MailingAttachmentResponse.model_validate(attachment)


@router.delete("/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mailing_attachment(
    attachment_id: int,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    _: User = Depends(get_current_user),
) -> Response:
    try:
        await MailingService(session, settings).delete_orphan_attachment(attachment_id)
    except MailingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MailingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=MailingListResponse)
async def list_mailings(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    q: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    content: Literal["products", "companies", "both"] | None = Query(None),
    created_by: str | None = Query(None),
    date_from: date | None = Query(None),
    date_to: date | None = Query(None),
    sort_by: Literal[
        "created_at",
        "id",
        "title",
        "status",
        "created_by",
        "sent_count",
        "recipients_count",
    ] = Query("created_at"),
    sort_order: Literal["asc", "desc"] = Query("desc"),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> MailingListResponse:
    items, total = await MailingService(session).list_mailings(
        limit=limit,
        offset=offset,
        q=q,
        status=status_filter,
        content=content,
        created_by=created_by,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return MailingListResponse(
        items=[MailingResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=MailingDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_mailing(
    payload: MailingCreateRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> MailingDetailResponse:
    try:
        mailing = await MailingService(session, settings).create(
            payload, current_user.username
        )
    except MailingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except MailingDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось отправить письмо через Битрикс24: {exc}",
        ) from exc
    return MailingDetailResponse.model_validate(mailing)


@router.get("/{mailing_id}", response_model=MailingDetailResponse)
async def get_mailing(
    mailing_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> MailingDetailResponse:
    try:
        mailing = await MailingService(session).get(mailing_id)
    except MailingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return MailingDetailResponse.model_validate(mailing)


@router.put("/{mailing_id}", response_model=MailingDetailResponse)
async def update_mailing(
    mailing_id: int,
    payload: MailingCreateRequest,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    current_user: User = Depends(get_current_user),
) -> MailingDetailResponse:
    try:
        mailing = await MailingService(session, settings).update(
            mailing_id, payload, current_user.username
        )
    except MailingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MailingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except MailingValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except MailingDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Не удалось отправить письмо через Битрикс24: {exc}",
        ) from exc
    return MailingDetailResponse.model_validate(mailing)


@router.delete("/{mailing_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mailing(
    mailing_id: int,
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> Response:
    try:
        await MailingService(session).delete(mailing_id)
    except MailingNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MailingConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
