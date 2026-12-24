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
from app.services.catalog_search import (
    create_catalog_http_client,
    normalize_keywords,
    search_productcenter,
    search_proizvoditel_rf,
)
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
            regions_raw = params.get("regions")
            regions = (
                [
                    str(item).strip()
                    for item in regions_raw
                    if isinstance(item, str) and item.strip()
                ]
                if isinstance(regions_raw, list)
                else []
            )
            if not regions:
                legacy_region = params.get("region")
                if isinstance(legacy_region, str) and legacy_region.strip():
                    regions = [legacy_region.strip()]
            active_only = bool(params.get("active_only", True))
            keywords_raw = params.get("keywords")
            extra_keywords = (
                [str(item).strip() for item in keywords_raw if str(item).strip()]
                if isinstance(keywords_raw, list)
                else []
            )

        if not okved_codes:
            raise ValueError("Не указаны коды ОКВЭД для поиска компаний")

        cancelled = False
        successful_providers = 0
        last_error: str | None = None
        for provider in providers:
            if await self._is_cancelled():
                cancelled = True
                break
            try:
                if provider == "checko":
                    await self._log(LogLevel.INFO, "Провайдер: Чекко API")
                    region_options: list[str | None] = list(regions) if regions else [None]
                    for okved in okved_codes:
                        for region_code in region_options:
                            if await self._is_cancelled():
                                cancelled = True
                                break
                            label = f"ОКВЭД {okved}"
                            if region_code:
                                label = f"{label}, регион {region_code}"
                            await self._log(
                                LogLevel.INFO, f"Чекко: поиск по {label}"
                            )
                            raw_records = await checko.search_by_okved(
                                okved,
                                region=region_code,
                                active_only=active_only,
                            )
                            parsed = [
                                item
                                for record in raw_records
                                if (item := parse_checko_search_record(record)) is not None
                            ]
                            linked_new, updated = await self._save_companies(
                                parsed, provider, matched_okved=okved
                            )
                            self._pages += 1
                            self._companies += linked_new
                            await self._add_stats(pages=1, items=linked_new)
                            await self._publish_progress(provider)
                            await self._log(
                                LogLevel.INFO,
                                f"Чекко: {label} — найдено {len(raw_records)}, "
                                f"новых компаний: {linked_new}, обновлено: {updated}",
                            )
                        if cancelled:
                            break
                    successful_providers += 1
                elif provider in {"productcenter", "proizvoditel_rf"}:
                    keywords = normalize_keywords(extra_keywords)
                    if not keywords:
                        await self._log(
                            LogLevel.WARNING,
                            f"Провайдер {provider}: не указаны ключевые слова для каталога",
                        )
                        continue
                    title = (
                        "ProductCenter"
                        if provider == "productcenter"
                        else "Производитель.рф"
                    )
                    await self._log(
                        LogLevel.INFO,
                        f"Провайдер: {title} (ключевые слова: {', '.join(keywords)})",
                    )
                    async with create_catalog_http_client() as client:
                        if provider == "productcenter":
                            companies = await search_productcenter(client, keywords)
                        else:
                            companies = await search_proizvoditel_rf(client, keywords)
                    linked_new, updated = await self._save_companies(
                        companies, provider, matched_okved=None
                    )
                    self._pages += 1
                    self._companies += linked_new
                    await self._add_stats(pages=1, items=linked_new)
                    await self._publish_progress(provider)
                    await self._log(
                        LogLevel.INFO,
                        f"{title}: найдено {len(companies)}, "
                        f"новых компаний: {linked_new}, обновлено: {updated}",
                    )
                    successful_providers += 1
                else:
                    await self._log(
                        LogLevel.WARNING, f"Провайдер {provider} пока не поддерживается"
                    )
            except Exception as exc:
                last_error = str(exc)
                self._errors += 1
                logger.exception("Provider %s failed in run %s", provider, self.run_id)
                await self._log(
                    LogLevel.ERROR, f"Ошибка провайдера {provider}: {exc}"
                )
                await self._add_stats(errors=1)
                await self._publish_progress(provider)
            if cancelled:
                break

        if cancelled or await self._is_cancelled():
            await self._log(LogLevel.INFO, "Поиск компаний отменён")
            await self._finish(RunStatus.CANCELLED)
        elif successful_providers == 0 and last_error:
            raise RuntimeError(last_error)
        else:
            await self._log(LogLevel.INFO, "Поиск компаний завершён")
            await self._finish(RunStatus.COMPLETED)

    async def _save_companies(
        self,
        records: list[dict[str, Any]],
        provider: str,
        matched_okved: str | None,
    ) -> tuple[int, int]:
        linked_new = 0
        updated = 0
        async with self.session_factory() as session:
            repo = CompanyRepository(session)
            for parsed in records:
                if not parsed:
                    continue
                company: Company | None = None
                inn = parsed.get("inn")
                if inn:
                    company = await repo.get_by_inn(str(inn))
                domain = parsed.get("website_domain")
                if company is None and domain:
                    company = await repo.get_by_domain(str(domain))
                name = parsed.get("name")
                if company is None and name:
                    company = await repo.find_by_name(str(name))

                okved_codes = [
                    str(code)
                    for code in (parsed.get("okved_codes") or [])
                    if str(code).strip()
                ]
                main_okved = parsed.get("okved_main")
                if main_okved and str(main_okved) not in okved_codes:
                    okved_codes.append(str(main_okved))
                if matched_okved and matched_okved not in okved_codes:
                    okved_codes.append(matched_okved)

                website = parsed.get("website")
                origin = parsed.get("origin")
                if company is None:
                    company = Company(
                        inn=str(inn) if inn else None,
                        ogrn=str(parsed["ogrn"]) if parsed.get("ogrn") else None,
                        name=str(name or "Без названия")[:500],
                        full_name=(
                            str(parsed["full_name"])[:1000]
                            if parsed.get("full_name")
                            else None
                        ),
                        status=(
                            str(parsed["status"])[:120]
                            if parsed.get("status")
                            else None
                        ),
                        okved_main=(
                            str(main_okved)[:20] if main_okved else None
                        ),
                        okved_codes=okved_codes,
                        region=(
                            str(parsed["region"])[:255]
                            if parsed.get("region")
                            else None
                        ),
                        region_code=(
                            str(parsed["region_code"])[:10]
                            if parsed.get("region_code")
                            else None
                        ),
                        city=(
                            str(parsed["city"])[:255]
                            if parsed.get("city")
                            else None
                        ),
                        address=(
                            str(parsed["address"])
                            if parsed.get("address")
                            else None
                        ),
                        website=str(website) if website else None,
                        website_domain=(
                            str(domain) if domain else None
                        ),
                        emails=list(parsed.get("emails") or []),
                        phones=list(parsed.get("phones") or []),
                        origins=[origin] if isinstance(origin, dict) else [],
                    )
                    await repo.add(company)
                else:
                    updated += 1
                    if name and not company.name:
                        company.name = str(name)[:500]
                    if parsed.get("full_name") and not company.full_name:
                        company.full_name = str(parsed["full_name"])[:1000]
                    if parsed.get("status") and not company.status:
                        company.status = str(parsed["status"])[:120]
                    if main_okved and not company.okved_main:
                        company.okved_main = str(main_okved)[:20]
                    if parsed.get("region") and not company.region:
                        company.region = str(parsed["region"])[:255]
                    if parsed.get("region_code") and not company.region_code:
                        company.region_code = str(parsed["region_code"])[:10]
                    if parsed.get("city") and not company.city:
                        company.city = str(parsed["city"])[:255]
                    if parsed.get("address") and not company.address:
                        company.address = str(parsed["address"])
                    if website and not company.website:
                        company.website = str(website)
                        company.website_domain = str(domain) if domain else None
                    existing_codes = list(company.okved_codes or [])
                    for code in okved_codes:
                        if code not in existing_codes:
                            existing_codes.append(code)
                    company.okved_codes = existing_codes
                    if parsed.get("emails"):
                        existing_emails = list(company.emails or [])
                        for email in parsed["emails"]:
                            if email not in existing_emails:
                                existing_emails.append(email)
                        company.emails = existing_emails
                    if parsed.get("phones"):
                        existing_phones = list(company.phones or [])
                        for phone in parsed["phones"]:
                            if phone not in existing_phones:
                                existing_phones.append(phone)
                        company.phones = existing_phones
                    if isinstance(origin, dict):
                        company.origins = merge_origin(company.origins, origin)

                if not await repo.run_link_exists(self.run_id, company.id):
                    await repo.add_run_link(
                        self.run_id,
                        company.id,
                        provider,
                        matched_okved[:20] if matched_okved else None,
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
