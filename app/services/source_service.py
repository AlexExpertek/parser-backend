import re
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Source
from app.repositories.sources import SourceData, SourceRepository
from app.schemas.source import SourceCreateRequest, SourceUpdateRequest

_TRANSLITERATION = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def _slugify(value: str) -> str:
    chars: list[str] = []
    for char in value.lower():
        if char in _TRANSLITERATION:
            chars.append(_TRANSLITERATION[char])
        elif char.isascii() and (char.isalnum() or char in "-_"):
            chars.append(char)
        else:
            chars.append("-")
    slug = re.sub(r"[-_]+", "-", "".join(chars)).strip("-_")
    return slug[:80].strip("-_")


def _key_from_base_url(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").lower()
    if not host or host.replace(".", "").isdigit() or host == "localhost":
        return ""
    labels = [label for label in host.split(".") if label and label != "www"]
    if not labels:
        return ""
    return _slugify(labels[0])


def generate_source_key_candidate(base_url: str, name: str) -> str:
    return _key_from_base_url(base_url) or _slugify(name) or "source"


class SourceNotFoundError(LookupError):
    pass


class SourceConflictError(ValueError):
    pass


class SourceInUseError(RuntimeError):
    pass


def source_data_from_payload(
    payload: SourceCreateRequest | SourceUpdateRequest,
    key: str,
) -> SourceData:
    return SourceData(
        key=key,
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

    async def _generate_unique_key(self, base_url: str, name: str) -> str:
        base = generate_source_key_candidate(base_url, name)
        candidate = base
        suffix = 2
        while await self.repo.get_by_key(candidate) is not None:
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate

    async def create(self, payload: SourceCreateRequest) -> Source:
        if payload.key:
            key = payload.key
            if await self.repo.get_by_key(key) is not None:
                raise SourceConflictError(f"Источник с ключом «{key}» уже существует")
        else:
            key = await self._generate_unique_key(payload.base_url, payload.name)
        data = source_data_from_payload(payload, key)
        return await self.repo.create(data)

    async def update(self, source_id: int, payload: SourceUpdateRequest) -> Source:
        source = await self.repo.get(source_id)
        if source is None:
            raise SourceNotFoundError("Источник не найден")
        key = source.key
        if payload.key:
            key = payload.key
            existing = await self.repo.get_by_key(key)
            if existing is not None and existing.id != source_id:
                raise SourceConflictError(f"Источник с ключом «{key}» уже существует")
        data = source_data_from_payload(payload, key)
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
