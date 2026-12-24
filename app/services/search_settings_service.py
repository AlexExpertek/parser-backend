from typing import Any

from app.core.config import Settings
from app.db.models import SearchSetting
from app.parser.config import KeywordConfig, load_keywords
from app.parser.filter.keywords import KeywordMatcher
from app.parser.models import KeywordMatch
from app.repositories.search_settings import SearchSettingsRepository


class SearchSettingsService:
    def __init__(self, session: Any, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.repository = SearchSettingsRepository(session)

    async def ensure_active(self) -> SearchSetting:
        active = await self.repository.get_active()
        if active is not None:
            return active
        config = load_keywords(self.settings.keywords_config_path)
        return await self.repository.create_version(
            config=config.model_dump(mode="json"),
            comment="Начальная конфигурация из config/keywords.yaml",
            created_by="system",
        )

    async def get_active_config(self) -> KeywordConfig:
        active = await self.ensure_active()
        return KeywordConfig.model_validate(active.config)

    async def save(
        self,
        config: KeywordConfig,
        comment: str | None,
        username: str,
    ) -> SearchSetting:
        cleaned_comment = (comment or "").strip() or None
        return await self.repository.create_version(
            config=config.model_dump(mode="json"),
            comment=cleaned_comment,
            created_by=username,
        )

    async def list_versions(
        self, limit: int = 50, offset: int = 0
    ) -> tuple[list[SearchSetting], int]:
        return await self.repository.list_versions(limit=limit, offset=offset)

    async def restore(self, version: int, username: str) -> SearchSetting | None:
        old = await self.repository.get_by_version(version)
        if old is None:
            return None
        return await self.repository.create_version(
            config=old.config,
            comment=f"Восстановлена версия {version}",
            created_by=username,
        )

    async def preview(
        self,
        *,
        config: KeywordConfig | None,
        name: str,
        description: str,
        characteristics: dict[str, Any],
    ) -> KeywordMatch:
        effective = config if config is not None else await self.get_active_config()
        matcher = KeywordMatcher.from_config(effective)
        return matcher.match(name, description, characteristics)
