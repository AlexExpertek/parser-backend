from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Source
from app.repositories.sources import SourceData, SourceRepository
from app.schemas.source import SourceCreateRequest, SourceUpdateRequest


class SourceNotFoundError(LookupError):
    pass


class SourceConflictError(ValueError):
    pass


class SourceInUseError(RuntimeError):
    pass


def source_data_from_payload(
    payload: SourceCreateRequest | SourceUpdateRequest,
) -> SourceData:
    return SourceData(
        key=payload.key,
        name=payload.name,
        base_url=payload.base_url,
        start_urls=list(payload.start_urls),
        mode=payload.mode,
        max_pages=payload.max_pages,
        max_depth=payload.max_depth,
        delay_seconds=payload.delay_seconds,
        obey_robots=payload.obey_robots,
        include_patterns=list(payload.include_patterns),
        exclude_patterns=list(payload.exclude_patterns),
        product_link_patterns=list(payload.product_link_patterns),
        selectors=dict(payload.selectors),
        auth=dict(payload.auth),
        enabled=payload.enabled,
    )


class SourceService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = SourceRepository(session)

    async def list_sources(self) -> list[Source]:
        return await self.repo.list_all()

    async def get(self, source_id: int) -> Source:
        source = await self.repo.get(source_id)
        if source is None:
            raise SourceNotFoundError("Источник не найден")
        return source

    async def create(self, payload: SourceCreateRequest) -> Source:
        data = source_data_from_payload(payload)
        if await self.repo.get_by_key(data.key) is not None:
            raise SourceConflictError(f"Источник с ключом «{data.key}» уже существует")
        return await self.repo.create(data)

    async def update(self, source_id: int, payload: SourceUpdateRequest) -> Source:
        source = await self.repo.get(source_id)
        if source is None:
            raise SourceNotFoundError("Источник не найден")
        data = source_data_from_payload(payload)
        existing = await self.repo.get_by_key(data.key)
        if existing is not None and existing.id != source_id:
            raise SourceConflictError(f"Источник с ключом «{data.key}» уже существует")
        return await self.repo.update(source, data)

    async def delete(self, source_id: int) -> None:
        source = await self.repo.get(source_id)
        if source is None:
            raise SourceNotFoundError("Источник не найден")
        if await self.repo.has_related_data(source_id):
            raise SourceInUseError(
                "Нельзя удалить источник: у него уже есть страницы или найденные товары. "
                "Отключите его вместо удаления."
            )
        await self.repo.delete(source)
