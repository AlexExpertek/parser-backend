from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Source
from app.repositories.sources import SourceRepository
from app.schemas.source import SourceCreateRequest, SourceUpdateRequest


class SourceNotFoundError(LookupError):
    pass


class SourceConflictError(ValueError):
    pass


class SourceInUseError(RuntimeError):
    pass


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
        if await self.repo.get_by_key(payload.key) is not None:
            raise SourceConflictError(f"Источник с ключом «{payload.key}» уже существует")
        return await self.repo.create(payload)

    async def update(self, source_id: int, payload: SourceUpdateRequest) -> Source:
        source = await self.repo.get(source_id)
        if source is None:
            raise SourceNotFoundError("Источник не найден")
        existing = await self.repo.get_by_key(payload.key)
        if existing is not None and existing.id != source_id:
            raise SourceConflictError(f"Источник с ключом «{payload.key}» уже существует")
        return await self.repo.update(source, payload)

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
