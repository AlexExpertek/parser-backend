from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

import app.db.models  # noqa: F401  (register all ORM tables in metadata)
from app.core.config import Settings, get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.models import User

BACKEND_ROOT = Path(__file__).resolve().parents[1]


@dataclass(slots=True)
class TestDatabase:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    schema: str


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.counters: dict[str, int] = {}
        self.published: list[tuple[str, str]] = []

    async def get(self, key: str) -> Any:
        if key in self.counters:
            return str(self.counters[key])
        return self.values.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> bool:
        self.values[key] = value
        return True

    async def incr(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        self.values[key] = str(self.counters[key])
        return self.counters[key]

    async def exists(self, key: str) -> int:
        return int(key in self.values)

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1

    async def expire(self, key: str, seconds: int) -> bool:
        return True

    async def aclose(self) -> None:
        return None


class FakeArqPool:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any:
        self.jobs.append((function, args, kwargs))
        return object()


@pytest.fixture
def fake_redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def fake_arq_pool() -> FakeArqPool:
    return FakeArqPool()


@pytest_asyncio.fixture
async def test_db(tmp_path: Path) -> AsyncIterator[TestDatabase]:
    base = get_settings()
    settings = base.model_copy(
        update={
            "data_dir": tmp_path / "data",
            "raw_cache_enabled": False,
            "max_concurrent_fetches": 2,
            "playwright_concurrency": 1,
            "request_timeout_seconds": 5.0,
            "http_retries": 0,
            "default_delay_seconds": 0.0,
            "sources_config_path": BACKEND_ROOT / "config" / "sources.yaml",
            "keywords_config_path": BACKEND_ROOT / "config" / "keywords.yaml",
            "checko_api_key": "test-checko-key",
        }
    )
    schema = f"pytest_parser_{uuid4().hex[:12]}"
    admin_engine = create_async_engine(settings.database_url)
    engine: AsyncEngine | None = None
    try:
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            connect_args={"server_settings": {"search_path": schema}},
        )
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            session.add(
                User(
                    username=settings.admin_username,
                    password_hash=hash_password(settings.admin_password),
                    is_active=True,
                )
            )
            await session.commit()
        yield TestDatabase(
            settings=settings,
            engine=engine,
            session_factory=session_factory,
            schema=schema,
        )
    finally:
        if engine is not None:
            await engine.dispose()
        async with admin_engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()
