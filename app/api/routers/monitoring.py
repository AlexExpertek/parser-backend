from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_redis
from app.db.models import User
from app.db.session import get_session
from app.schemas.monitoring import MonitoringOverviewResponse
from app.services.monitoring_service import MonitoringService

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


@router.get("/overview", response_model=MonitoringOverviewResponse)
async def monitoring_overview(
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
    _: User = Depends(get_current_user),
) -> MonitoringOverviewResponse:
    return await MonitoringService(session, redis).overview()
