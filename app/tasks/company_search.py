from typing import Any

from redis.asyncio import Redis

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.company_search_service import CompanySearchService


async def run_company_search_job(ctx: dict[str, Any], run_id: int) -> None:
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        service = CompanySearchService(
            run_id=run_id,
            session_factory=get_session_factory(),
            redis=redis,
            settings=settings,
        )
        await service.run()
    finally:
        await redis.aclose()
