from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Item, Page, Source
from app.parser.config import SourceConfig


@dataclass(slots=True)
class SourceData:
    key: str
    name: str
    base_url: str
    start_urls: list[str]
    mode: str
    max_pages: int | None
    max_depth: int | None
    delay_seconds: float | None
    obey_robots: bool
    include_patterns: list[str]
    exclude_patterns: list[str]
    product_link_patterns: list[str]
    selectors: dict[str, Any]
    auth: dict[str, Any]
    enabled: bool


class SourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, source_id: int) -> Source | None:
        return await self.session.get(Source, source_id)

    async def get_by_key(self, key: str) -> Source | None:
        result = await self.session.execute(select(Source).where(Source.key == key))
        return result.scalar_one_or_none()

    async def list_all(self) -> list[Source]:
        result = await self.session.execute(select(Source).order_by(Source.id))
        return list(result.scalars().all())

    async def list_enabled(self) -> list[Source]:
        result = await self.session.execute(
            select(Source).where(Source.enabled.is_(True)).order_by(Source.id)
        )
        return list(result.scalars().all())

    def _apply_payload(self, source: Source, payload: SourceData) -> None:
        source.key = payload.key
        source.name = payload.name
        source.base_url = payload.base_url
        source.start_urls = list(payload.start_urls)
        source.mode = payload.mode
        source.max_pages = payload.max_pages
        source.max_depth = payload.max_depth
        source.delay_seconds = payload.delay_seconds
        source.obey_robots = payload.obey_robots
        source.include_patterns = list(payload.include_patterns)
        source.exclude_patterns = list(payload.exclude_patterns)
        source.product_link_patterns = list(payload.product_link_patterns)
        source.selectors = dict(payload.selectors)
        source.auth = dict(payload.auth)
        source.enabled = payload.enabled

    async def create(self, payload: SourceData) -> Source:
        source = Source(key=payload.key)
        self._apply_payload(source, payload)
        self.session.add(source)
        await self.session.commit()
        await self.session.refresh(source)
        return source

    async def update(self, source: Source, payload: SourceData) -> Source:
        self._apply_payload(source, payload)
        await self.session.commit()
        await self.session.refresh(source)
        return source

    async def delete(self, source: Source) -> None:
        await self.session.delete(source)
        await self.session.commit()

    async def has_related_data(self, source_id: int) -> bool:
        has_items = await self.session.scalar(
            select(exists().where(Item.source_id == source_id))
        )
        if has_items:
            return True
        has_pages = await self.session.scalar(
            select(exists().where(Page.source_id == source_id))
        )
        return bool(has_pages)

    async def sync_configs(self, configs: list[SourceConfig]) -> dict[str, Source]:
        result_map: dict[str, Source] = {}
        for config in configs:
            existing = await self.get_by_key(config.key)
            if existing is None:
                source = Source(
                    key=config.key,
                    name=config.name,
                    base_url=config.base_url,
                    start_urls=list(config.start_urls),
                    mode=config.mode,
                    max_pages=config.max_pages,
                    max_depth=config.max_depth,
                    delay_seconds=config.delay_seconds,
                    obey_robots=config.obey_robots,
                    include_patterns=list(config.include_patterns),
                    exclude_patterns=list(config.exclude_patterns),
                    product_link_patterns=list(config.product_link_patterns),
                    selectors=dict(config.selectors),
                    auth=config.auth.model_dump(mode="json") if config.auth else {},
                    enabled=config.enabled,
                )
                self.session.add(source)
                result_map[config.key] = source
            else:
                existing.name = config.name
                existing.base_url = config.base_url
                existing.start_urls = list(config.start_urls)
                existing.mode = config.mode
                existing.max_pages = config.max_pages
                existing.max_depth = config.max_depth
                existing.delay_seconds = config.delay_seconds
                existing.obey_robots = config.obey_robots
                existing.include_patterns = list(config.include_patterns)
                existing.exclude_patterns = list(config.exclude_patterns)
                existing.product_link_patterns = list(config.product_link_patterns)
                existing.selectors = dict(config.selectors)
                existing.auth = config.auth.model_dump(mode="json") if config.auth else {}
                existing.enabled = config.enabled
                result_map[config.key] = existing
        await self.session.commit()
        for source in result_map.values():
            await self.session.refresh(source)
        return result_map


def source_to_config(source: Source) -> SourceConfig:
    return SourceConfig.model_validate(
        {
            "key": source.key,
            "name": source.name,
            "base_url": source.base_url,
            "start_urls": list(source.start_urls or []),
            "mode": source.mode,
            "max_pages": source.max_pages,
            "max_depth": source.max_depth,
            "delay_seconds": source.delay_seconds,
            "obey_robots": source.obey_robots,
            "include_patterns": list(source.include_patterns or []),
            "exclude_patterns": list(source.exclude_patterns or []),
            "product_link_patterns": list(source.product_link_patterns or []),
            "selectors": dict(source.selectors or {}),
            "auth": source.auth or None,
            "enabled": source.enabled,
        }
    )
