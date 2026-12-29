from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.enums import RunStatus
from app.db.models import CrawlRun
from app.parser.config import KeywordConfig, load_sources
from app.repositories.runs import RunRepository
from app.repositories.sources import SourceRepository
from app.services.event_bus import cancel_key
from app.services.search_settings_service import SearchSettingsService

DEFAULT_FULL_COMPANY_SEARCH: dict[str, Any] = {
    "providers": ["checko", "productcenter", "proizvoditel_rf", "google"],
    "okved_codes": ["24.42", "23.99"],
    "keywords": ["алюминий", "теплоизоляция", "утеплитель", "минеральная вата"],
    "regions": [],
    "active_only": True,
}


def _full_company_search_params(company_search: dict[str, Any] | None) -> dict[str, Any]:
    source = company_search or DEFAULT_FULL_COMPANY_SEARCH
    return {
        "providers": list(source.get("providers") or DEFAULT_FULL_COMPANY_SEARCH["providers"]),
        "okved_codes": list(source.get("okved_codes") or []),
        "keywords": list(source.get("keywords") or []),
        "regions": list(source.get("regions") or []),
        "active_only": bool(source.get("active_only", True)),
    }


class EnqueueError(RuntimeError):
    pass


async def seed_sources_from_config(session: AsyncSession, settings: Settings) -> dict[str, Any]:
    repo = SourceRepository(session)
    existing = await repo.list_all()
    if existing:
        return {source.key: source for source in existing}
    configs = load_sources(settings.sources_config_path)
    return await repo.sync_configs(configs)


class RunService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        *,
        arq_pool: Any | None = None,
        redis: Redis | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self.arq_pool = arq_pool
        self.redis = redis
        self.runs = RunRepository(session)

    async def create_run(
        self,
        *,
        trigger: str = "manual",
        source_keys: list[str] | None = None,
        search_config: KeywordConfig | None = None,
        kind: str = "crawl",
        company_search: dict[str, Any] | None = None,
    ) -> CrawlRun:
        if self.arq_pool is None:
            raise EnqueueError("Task queue is not configured")
        params: dict[str, Any] = {}
        if kind == "company_search":
            search_params = company_search or {}
            params["providers"] = search_params.get("providers") or ["checko"]
            params["okved_codes"] = search_params.get("okved_codes") or []
            params["keywords"] = search_params.get("keywords") or []
            params["regions"] = search_params.get("regions") or []
            params["active_only"] = bool(search_params.get("active_only", True))
            job_function = "run_company_search_job"
        else:
            if kind != "full":
                kind = "crawl"
            if source_keys:
                params["source_keys"] = source_keys
            search_service = SearchSettingsService(self.session, self.settings)
            if search_config is not None:
                params["search_config"] = search_config.model_dump(mode="json")
                params["search_source"] = "override"
            else:
                active_setting = await search_service.ensure_active()
                params["search_config"] = active_setting.config
                params["search_settings_version"] = active_setting.version
                params["search_source"] = "global"
            if kind == "full":
                params.update(_full_company_search_params(company_search))
                job_function = "run_full_job"
            else:
                job_function = "run_parser_job"
        run = await self.runs.create(trigger=trigger, params=params, kind=kind)
        try:
            await self.arq_pool.enqueue_job(
                job_function,
                run.id,
                _job_id=f"run-{run.id}",
            )
        except Exception as exc:
            await self.runs.finish(
                run.id,
                status=RunStatus.FAILED,
                error_message=f"Failed to enqueue task: {exc}",
            )
            raise EnqueueError(str(exc)) from exc
        return run

    async def cancel_run(self, run_id: int) -> CrawlRun | None:
        run, accepted = await self.runs.request_cancel(run_id)
        if run is not None and accepted and self.redis is not None:
            await self.redis.set(cancel_key(run_id), "1", ex=86400)
        return run
