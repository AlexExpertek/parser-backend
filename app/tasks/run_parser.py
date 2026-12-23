from typing import Any

from redis.asyncio import Redis

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.services.pipeline_service import PipelineService


async def run_parser_job(ctx: dict[str, Any], run_id: int) -> None:
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        pipeline = PipelineService(
            run_id=run_id,
            session_factory=get_session_factory(),
            redis=redis,
            settings=settings,
        )
        await pipeline.run()
    finally:
        await redis.aclose()
