import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from arq import create_pool
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.core.queue import arq_redis_settings
from app.db.session import get_engine, get_session_factory
from app.services.auth_service import bootstrap_admin
from app.services.run_service import seed_sources_from_config
from app.services.search_settings_service import SearchSettingsService
from app.ws.router import router as ws_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings)

    app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)
    app.state.arq_pool = None
    try:
        app.state.arq_pool = await create_pool(arq_redis_settings(settings))
    except Exception:
        logger.exception("Redis queue is unavailable at startup")

    try:
        await bootstrap_admin(get_session_factory(), settings)
        async with get_session_factory()() as session:
            await seed_sources_from_config(session, settings)
            await SearchSettingsService(session, settings).ensure_active()
    except Exception:
        logger.exception("Startup bootstrap failed; check PostgreSQL and migrations")

    yield

    if app.state.arq_pool is not None:
        await app.state.arq_pool.aclose()
    await app.state.redis.aclose()
    await get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(ws_router)
    return app


app = create_app()
