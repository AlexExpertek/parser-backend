from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import User
from app.db.session import get_session
from app.repositories.contacts import ContactRepository
from app.schemas.contact import ContactListResponse, ContactResponse

router = APIRouter(prefix="/contacts", tags=["contacts"])


@router.get("", response_model=ContactListResponse)
async def list_contacts(
    run_id: int | None = Query(None),
    company_id: int | None = Query(None),
    q: str | None = Query(None),
    source_type: str | None = Query(None),
    email_only: bool = Query(False),
    industry_id: int | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> ContactListResponse:
    contacts, total = await ContactRepository(session).list_contacts(
        run_id=run_id,
        company_id=company_id,
        q=q,
        source_type=source_type,
        email_only=email_only,
        industry_id=industry_id,
        limit=limit,
        offset=offset,
    )
    return ContactListResponse(
        items=[ContactResponse.model_validate(contact) for contact in contacts],
        total=total,
        limit=limit,
        offset=offset,
    )
