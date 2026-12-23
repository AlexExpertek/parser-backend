from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.db.models import Source, User
from app.db.session import get_session
from app.repositories.sources import SourceRepository
from app.schemas.source import SourceResponse

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("", response_model=list[SourceResponse])
async def list_sources(
    session: AsyncSession = Depends(get_session),
    _: User = Depends(get_current_user),
) -> list[Source]:
    return await SourceRepository(session).list_all()
