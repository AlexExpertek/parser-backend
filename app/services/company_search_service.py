import logging
from collections.abc import Callable
from typing import Any

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.enums import LogLevel, RunStatus
from app.db.models import Company
from app.repositories.companies import CompanyRepository
from app.repositories.logs import LogRepository
from app.repositories.runs import RunRepository
from app.services.checko import (
    CheckoClient,
    merge_origin,
    parse_checko_search_record,
)
from app.services.event_bus import EventBus, cancel_key

logger = logging.getLogger(__name__)


class CompanySearchService:
    def __init__(
        self,
        run_id: int,
        session_factory: async_sessionmaker[AsyncSession],
        redis: Redis,
        settings: Settings,
        checko_factory: Callable[[Settings, Redis | None], CheckoClient] = CheckoClient,
    ) -> None:
        self.run_id = run_id
        self.session_factory = session_factory
        self.redis = redis
        self.settings = settings
        self.checko_factory = checko_factory
        self.events = EventBus(redis)

        self._pages = 0
        self._companies = 0
        self._errors = 0

    async def run(self) -> None:
        checko = self.checko_factory(self.settings, self.redis)
        try:
            await self._execute(checko)
        except Exception as exc:
            logger.exception("Company search run %s failed", self.run_id)
            await self._safe_log(LogLevel.ERROR, f"Ошибка поиска компаний: {exc}")
            await self._finish(RunStatus.FAILED, error_message=str(exc))
        finally:
            await checko.close()

    async def _execute(self, checko: CheckoClient) -> None:
        async with self.session_factory() as session:
            runs = RunRepository(session)
            run = await runs.get(self.run_id)
            if run is None:
                logger.warning("Run %s not found", self.run_id)
                return
            if run.cancel_requested:
                await runs.finish(self.run_id, RunStatus.CANCELLED)
                await self.events.publish(
                    self.run_id, "status", {"status": RunStatus.CANCELLED.value}
                )
                return

            await runs.mark_running(self.run_id)
            await self.events.publish(
                self.run_id,
                "status",
                {
                    "status": RunStatus.RUNNING.value,
                    "pages_processed": self._pages,
                    "items_found": self._companies,
                    "errors_count": self._errors,
                },
            )
            await self._log(LogLevel.INFO, "Поиск компаний начат")

            params = run.params if isinstance(run.params, dict) else {}
            providers_raw = params.get("providers")
            providers = (
                [str(item) for item in providers_raw if isinstance(item, str)]
                if isinstance(providers_raw, list)
                else ["checko"]
            )
            okved_raw = params.get("okved_codes")
            okved_codes = (
                [str(item).strip() for item in okved_raw if str(item).strip()]
                if isinstance(okved_raw, list)
                else []
            )
            region = params.get("region")
            region_value = (
                str(region).strip()
                if isinstance(region, str) and region.strip()
                else None
            )
            active_only = bool(params.get("active_only", True))

        if not okved_codes:
            raise ValueError("Не указаны коды ОКВЭД для поиска компаний")

        cancelled = False
        for provider in providers:
            if await self._is_cancelled():
                cancelled = True
                break
            if provider != "checko":
                await self._safe_log(
                    LogLevel.WARNING, f"Провайдер {provider} пока не поддерживается"
                )
                continue
            await self._log(LogLevel.INFO, "Провайдер: Checko API")
            for okved in okved_codes:
                if await self._is_cancelled():
                    cancelled = True
                    break
                await self._log(LogLevel.INFO, f"Checko: поиск по ОКВЭД {okved}")
                records = await checko.search_by_okved(
                    okved,
                    region=region_value,
                    active_only=active_only,
                )
                linked_new, updated = await self._save_records(
                    records, provider, okved
                )
                self._pages += 1
                self._companies += linked_new
                await self._add_stats(pages=1, items=linked_new)
                await self._publish_progress(provider)
                await self._log(
                    LogLevel.INFO,
                    f"Checko: ОКВЭД {okved} — найдено {len(records)}, "
                    f"новых компаний: {linked_new}, обновлено: {updated}",
                )
            if cancelled:
                break

        if cancelled or await self._is_cancelled():
            await self._log(LogLevel.INFO, "Поиск компаний отменён")
            await self._finish(RunStatus.CANCELLED)
        else:
            await self._log(LogLevel.INFO, "Поиск компаний завершён")
            await self._finish(RunStatus.COMPLETED)

    async def _save_records(
        self,
        records: list[dict[str, Any]],
        provider: str,
        matched_okved: str,
    ) -> tuple[int, int]:
        linked_new = 0
        updated = 0
        async with self.session_factory() as session:
            repo = CompanyRepository(session)
            for record in records:
                parsed = parse_checko_search_record(record)
                if parsed is None:
                    continue
                company: Company | None = None
                if parsed["inn"]:
                    company = await repo.get_by_inn(parsed["inn"])
                if company is None and parsed["name"]:
                    company = await repo.find_by_name(parsed["name"])

                okved_codes = list(parsed.get("okved_codes") or [])
                main_okved = parsed.get("okved_main")
                if main_okved and main_okved not in okved_codes:
                    okved_codes.append(main_okved)
                if matched_okved not in okved_codes:
                    okved_codes.append(matched_okved)

                if company is None:
                    company = Company(
                        inn=parsed["inn"],
                        ogrn=parsed["ogrn"],
                        name=parsed["name"],
                        full_name=parsed["full_name"],
                        status=parsed["status"],
                        okved_main=parsed["okved_main"],
                        okved_codes=okved_codes,
                        region_code=parsed["region_code"],
                        address=parsed["address"],
                        origins=[parsed["origin"]],
                        emails=[],
                        phones=[],
                    )
                    await repo.add(company)
                else:
                    updated += 1
                    if parsed["name"] and not company.name:
                        company.name = parsed["name"]
                    if parsed["full_name"] and not company.full_name:
                        company.full_name = parsed["full_name"]
                    if parsed["status"] and not company.status:
                        company.status = parsed["status"]
                    if parsed["okved_main"] and not company.okved_main:
                        company.okved_main = parsed["okved_main"]
                    if parsed["region_code"] and not company.region_code:
                        company.region_code = parsed["region_code"]
                    if parsed["address"] and not company.address:
                        company.address = parsed["address"]
                    existing_codes = list(company.okved_codes or [])
                    for code in okved_codes:
                        if code not in existing_codes:
                            existing_codes.append(code)
                    company.okved_codes = existing_codes
                    company.origins = merge_origin(company.origins, parsed["origin"])

                if not await repo.run_link_exists(self.run_id, company.id):
                    await repo.add_run_link(
                        self.run_id,
                        company.id,
                        provider,
                        matched_okved[:20],
                    )
                    linked_new += 1
            await repo.commit()
        return linked_new, updated

    async def _add_stats(self, *, pages: int = 0, items: int = 0, errors: int = 0) -> None:
        if not (pages or items or errors):
            return
        async with self.session_factory() as session:
            await RunRepository(session).add_stats(
                self.run_id, pages=pages, items=items, errors=errors
            )

    async def _publish_progress(self, provider: str) -> None:
        try:
            await self.events.publish(
                self.run_id,
                "progress",
                {
                    "source_key": provider,
                    "pages_processed": self._pages,
                    "items_found": self._companies,
                    "errors_count": self._errors,
                },
            )
        except Exception:
            logger.warning("Failed to publish progress for run %s", self.run_id)

    async def _is_cancelled(self) -> bool:
        try:
            if await self.redis.exists(cancel_key(self.run_id)):
                return True
        except Exception:
            logger.warning("Redis cancel check failed for run %s", self.run_id)
        try:
            async with self.session_factory() as session:
                return await RunRepository(session).is_cancel_requested(self.run_id)
        except Exception:
            logger.exception("DB cancel check failed for run %s", self.run_id)
            return False

    async def _log(self, level: LogLevel | str, message: str) -> None:
        level_value = level.value if isinstance(level, LogLevel) else str(level)
        message = message[:2000]
        try:
            async with self.session_factory() as session:
                await LogRepository(session).add(self.run_id, level_value, message)
        except Exception:
            logger.exception("Failed to persist log for run %s", self.run_id)
        try:
            await self.events.publish(
                self.run_id,
                "log",
                {"level": level_value, "message": message},
            )
        except Exception:
            logger.warning("Failed to publish log event for run %s", self.run_id)

    async def _safe_log(self, level: LogLevel | str, message: str) -> None:
        try:
            await self._log(level, message)
        except Exception:
            logger.exception("Logging failed for run %s", self.run_id)

    async def _finish(
        self, status: RunStatus, *, error_message: str | None = None
    ) -> None:
        try:
            async with self.session_factory() as session:
                await RunRepository(session).finish(
                    self.run_id, status, error_message=error_message
                )
        except Exception:
            logger.exception("Failed to finish run %s", self.run_id)
        payload: dict[str, Any] = {
            "status": status.value,
            "pages_processed": self._pages,
            "items_found": self._companies,
            "errors_count": self._errors,
        }
        if error_message:
            payload["error_message"] = error_message
        try:
            await self.events.publish(self.run_id, "status", payload)
            if status in {RunStatus.COMPLETED, RunStatus.CANCELLED, RunStatus.FAILED}:
                await self.events.publish(self.run_id, "result", payload)
        except Exception:
            logger.warning("Failed to publish final events for run %s", self.run_id)
