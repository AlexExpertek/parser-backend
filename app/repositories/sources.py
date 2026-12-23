from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Source
from app.parser.config import SourceConfig


class SourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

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
