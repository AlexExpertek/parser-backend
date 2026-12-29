import asyncio
import logging
import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.exceptions import FetchError, SourceAuthError
from app.db.enums import FetchMode, LogLevel, RunStatus
from app.db.models import Contact, ContactIndustry, Item, ItemIndustry, Page
from app.parser.config import KeywordConfig, SourceConfig, load_keywords
from app.parser.dedupe.dedupe import DedupeTracker
from app.parser.discovery.links import LinkFilter, extract_links
from app.parser.extract.generic import extract_items
from app.parser.fetch.browser_fetcher import BrowserFetcher
from app.parser.fetch.cache import RawHtmlCache
from app.parser.fetch.detection import page_needs_browser
from app.parser.fetch.http_fetcher import HttpFetcher
from app.parser.fetch.rate_limit import DomainRateLimiter
from app.parser.fetch.robots import RobotsPolicy
from app.parser.filter.industries import IndustryClassifier, IndustryRule
from app.parser.filter.keywords import KeywordMatcher
from app.parser.models import ExtractedItem
from app.parser.normalize import (
    canonicalize_url,
    clean_text,
    extract_emails,
    extract_phones,
    normalize_article,
    normalize_phone,
    root_domain,
)
from app.repositories.contacts import ContactRepository
from app.repositories.industries import IndustryRepository
from app.repositories.items import ItemRepository
from app.repositories.logs import LogRepository
from app.repositories.pages import PageRepository
from app.repositories.runs import RunRepository
from app.repositories.sources import SourceRepository, source_to_config
from app.services.event_bus import EventBus, cancel_key
from app.services.search_settings_service import SearchSettingsService
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)


@dataclass
class _Outcome:
    requested_url: str
    depth: int = 0
    final_url: str | None = None
    status_code: int | None = None
    fetch_mode: str = "http"
    items: list[ExtractedItem] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    raw_path: str | None = None
    content_hash: str | None = None
    error: str | None = None
    skipped: bool = False
    warnings: list[str] = field(default_factory=list)


class PipelineService:
    def __init__(
        self,
        run_id: int,
        session_factory: async_sessionmaker[AsyncSession],
        redis: Redis,
        settings: Settings,
        *,
        finalize: bool = True,
    ) -> None:
        self.run_id = run_id
        self.session_factory = session_factory
        self.redis = redis
        self.settings = settings
        self.finalize = finalize
        self.error_message: str | None = None
        self.events = EventBus(redis)

        self._http: HttpFetcher | None = None
        self._browser: BrowserFetcher | None = None
        self._robots: RobotsPolicy | None = None
        self._cache: RawHtmlCache | None = None
        self._limiter = DomainRateLimiter()
        self._browser_hosts: set[str] = set()

        self._pages = 0
        self._items = 0
        self._errors = 0

    # ------------------------------------------------------------------ public
    async def run(self) -> RunStatus:
        self._setup_clients()
        try:
            return await self._execute()
        except Exception as exc:
            logger.exception("Run %s failed", self.run_id)
            self.error_message = str(exc)
            await self._safe_log(LogLevel.ERROR, f"Run failed: {exc}")
            if self.finalize:
                await self._finish(RunStatus.FAILED, error_message=str(exc))
            return RunStatus.FAILED
        finally:
            await self._cleanup()

    # ------------------------------------------------------------------ setup
    def _setup_clients(self) -> None:
        self._http = HttpFetcher(
            timeout=self.settings.request_timeout_seconds,
            retries=self.settings.http_retries,
        )
        self._browser = BrowserFetcher(
            timeout_seconds=max(30.0, self.settings.request_timeout_seconds * 1.5),
            concurrency=self.settings.playwright_concurrency,
        )
        self._robots = RobotsPolicy()
        self._cache = RawHtmlCache(
            Path(self.settings.data_dir) / "raw",
            enabled=self.settings.raw_cache_enabled,
        )

    async def _cleanup(self) -> None:
        for client in (self._http, self._robots, self._browser):
            if client is None:
                continue
            try:
                await client.close()
            except Exception:
                logger.exception("Failed to close client")

    # ------------------------------------------------------------------ execution
    async def _execute(self) -> RunStatus:
        async with self.session_factory() as session:
            runs = RunRepository(session)
            run = await runs.get(self.run_id)
            if run is None:
                logger.warning("Run %s not found", self.run_id)
                self.error_message = "Задача не найдена"
                return RunStatus.FAILED
            self._pages = run.pages_processed
            self._items = run.items_found
            self._errors = run.errors_count
            if run.cancel_requested:
                if self.finalize:
                    await runs.finish(self.run_id, RunStatus.CANCELLED)
                    await self.events.publish(
                        self.run_id,
                        "status",
                        {"status": RunStatus.CANCELLED.value},
                    )
                return RunStatus.CANCELLED

            await runs.mark_running(self.run_id)
            await self.events.publish(
                self.run_id,
                "status",
                {
                    "status": RunStatus.RUNNING.value,
                    "pages_processed": self._pages,
                    "items_found": self._items,
                    "errors_count": self._errors,
                },
            )
            await self._log(LogLevel.INFO, "Запуск парсера начат")

            source_rows = await SourceRepository(session).list_all()
            requested_keys_raw = run.params.get("source_keys") if run.params else None
            requested_keys = (
                set(requested_keys_raw)
                if isinstance(requested_keys_raw, list) and requested_keys_raw
                else None
            )
            selected_configs: list[tuple[SourceConfig, int]] = []
            for source in source_rows:
                if not source.enabled:
                    continue
                if requested_keys and source.key not in requested_keys:
                    continue
                config = source_to_config(source)
                if not config.enabled:
                    continue
                selected_configs.append((config, source.id))
            params = run.params if isinstance(run.params, dict) else {}
            raw_search_config = params.get("search_config")
            search_config_payload: dict[str, Any] | None = (
                raw_search_config if isinstance(raw_search_config, dict) else None
            )
            if search_config_payload is None:
                active_setting = await SearchSettingsService(session, self.settings).ensure_active()
                search_config_payload = active_setting.config
            industry_rows = await IndustryRepository(session).list_all()
            industry_rules = [
                IndustryRule(
                    id=row.id,
                    parent_id=row.parent_id,
                    name=row.name,
                    keywords=tuple(row.keywords or []),
                )
                for row in industry_rows
            ]

        if not selected_configs:
            await self._log(LogLevel.WARNING, "Нет включённых источников для обхода")
            if self.finalize:
                await self._finish(RunStatus.COMPLETED)
            return RunStatus.COMPLETED

        try:
            keyword_config = KeywordConfig.model_validate(search_config_payload)
        except Exception:
            logger.exception(
                "Run %s: invalid search_config snapshot, falling back to keywords.yaml", self.run_id
            )
            keyword_config = load_keywords(self.settings.keywords_config_path)
        matcher = KeywordMatcher.from_config(keyword_config)
        industry_classifier = IndustryClassifier(industry_rules)

        cancelled = False
        for config, source_id in selected_configs:
            if await self._is_cancelled():
                cancelled = True
                break
            await self.events.publish(
                self.run_id,
                "stage",
                {"stage": "source", "source_key": config.key, "status": "started"},
            )
            await self._log(LogLevel.INFO, f"Источник: {config.name} ({config.base_url})")
            try:
                await self._process_source(config, source_id, matcher, industry_classifier)
            except Exception as exc:
                logger.exception("Source %s failed", config.key)
                await self._log(
                    LogLevel.ERROR,
                    f"Ошибка источника {config.key}: {exc}",
                )
                await self._add_errors(1)
            await self.events.publish(
                self.run_id,
                "stage",
                {"stage": "source", "source_key": config.key, "status": "finished"},
            )

        if cancelled or await self._is_cancelled():
            await self._log(LogLevel.INFO, "Запуск отменён")
            if self.finalize:
                await self._finish(RunStatus.CANCELLED)
            return RunStatus.CANCELLED
        await self._log(LogLevel.INFO, "Обход завершён")
        if self.finalize:
            await self._finish(RunStatus.COMPLETED)
        return RunStatus.COMPLETED

    async def _process_source(
        self,
        config: SourceConfig,
        source_id: int,
        matcher: KeywordMatcher,
        industry_classifier: IndustryClassifier,
    ) -> None:
        max_pages = config.max_pages or self.settings.default_max_pages
        max_depth = (
            config.max_depth if config.max_depth is not None else self.settings.default_max_depth
        )
        delay = (
            config.delay_seconds
            if config.delay_seconds is not None
            else self.settings.default_delay_seconds
        )
        concurrency = max(1, self.settings.max_concurrent_fetches)

        link_filter = LinkFilter(
            config.base_url,
            config.start_urls,
            config.include_patterns,
            config.exclude_patterns,
            config.product_link_patterns,
        )
        frontier: deque[tuple[str, int]] = deque()
        queued: set[str] = set()
        for raw_url in config.start_urls:
            canonical = canonicalize_url(raw_url, config.base_url)
            if canonical and canonical not in queued:
                queued.add(canonical)
                frontier.append((canonical, 0))
        if not frontier:
            await self._log(LogLevel.WARNING, f"Источник {config.key}: нет стартовых URL")
            return

        assert self._http is not None and self._browser is not None
        self._http.clear_cookies()
        try:
            await self._browser.configure_session(config.key, None)
            session_payload = await self._prepare_source_session(config, source_id)

            dedupe = DedupeTracker()
            attempted = 0
            while frontier and attempted < max_pages:
                if await self._is_cancelled():
                    break
                batch: list[tuple[str, int]] = []
                while frontier and len(batch) < concurrency and attempted < max_pages:
                    batch.append(frontier.popleft())
                    attempted += 1
                if not batch:
                    break

                tasks = [self._fetch_and_analyze(url, depth, config, delay) for url, depth in batch]
                results = await asyncio.gather(*tasks, return_exceptions=True)
                outcomes: list[_Outcome] = []
                for (url, depth), result in zip(batch, results, strict=False):
                    if isinstance(result, BaseException):
                        outcomes.append(
                            _Outcome(
                                requested_url=url,
                                depth=depth,
                                error=f"{type(result).__name__}: {result}",
                            )
                        )
                    else:
                        outcomes.append(result)

                await self._persist_batch(
                    outcomes, config, source_id, matcher, dedupe, industry_classifier
                )

                for outcome in outcomes:
                    if outcome.skipped or outcome.error:
                        continue
                    next_depth = outcome.depth + 1
                    if next_depth > max_depth:
                        continue
                    for link in outcome.links:
                        if link in queued:
                            continue
                        if not link_filter.accept(link):
                            continue
                        queued.add(link)
                        pair = (link, next_depth)
                        if link_filter.is_product_link(link):
                            frontier.appendleft(pair)
                        else:
                            frontier.append(pair)

            if config.auth is not None:
                await self._save_source_session(config, source_id, session_payload)
        finally:
            await self._browser.close_context(config.key)
            self._http.clear_cookies()

    async def _prepare_source_session(
        self, config: SourceConfig, source_id: int
    ) -> dict[str, Any] | None:
        auth = config.auth
        if auth is None:
            return None
        assert self._http is not None and self._browser is not None

        payload: dict[str, Any] | None = None
        async with self.session_factory() as session:
            payload = await SessionService(session, self.settings).load(source_id)

        if payload is not None:
            storage_state = payload.get("storage_state") or None
            if auth.check_url:
                valid = await self._browser.check_session(
                    auth.check_url, auth.check_selector, storage_state
                )
                if not valid:
                    async with self.session_factory() as session:
                        await SessionService(session, self.settings).delete(source_id)
                    payload = None
            if payload is not None:
                self._http.load_cookies(payload.get("http_cookies") or [])
                await self._browser.configure_session(config.key, storage_state)
                await self._log(LogLevel.INFO, f"Сессия источника {config.key} загружена")
                return payload

        username = os.environ.get(auth.username_env)
        password = os.environ.get(auth.password_env)
        if not username or not password:
            raise SourceAuthError(
                f"Не заданы учётные данные для источника {config.key}: "
                f"{auth.username_env}, {auth.password_env}"
            )

        storage_state = await self._browser.login(auth, username, password)
        self._http.load_cookies(storage_state.get("cookies") or [])
        payload = {
            "storage_state": storage_state,
            "http_cookies": self._http.export_cookies(),
        }
        async with self.session_factory() as session:
            await SessionService(session, self.settings).save(
                source_id, payload, auth.session_ttl_minutes
            )
        await self._browser.configure_session(config.key, storage_state)
        await self._log(LogLevel.INFO, f"Выполнен вход на источник {config.key}, сессия сохранена")
        return payload

    async def _save_source_session(
        self,
        config: SourceConfig,
        source_id: int,
        payload: dict[str, Any] | None,
    ) -> None:
        auth = config.auth
        if auth is None or payload is None:
            return
        assert self._http is not None and self._browser is not None
        storage_state = await self._browser.export_storage_state(config.key)
        merged = {
            "storage_state": storage_state or payload.get("storage_state"),
            "http_cookies": self._http.export_cookies(),
        }
        try:
            async with self.session_factory() as session:
                await SessionService(session, self.settings).save(
                    source_id, merged, auth.session_ttl_minutes
                )
        except Exception as exc:
            logger.exception("Failed to save session for source %s", config.key)
            await self._safe_log(
                LogLevel.WARNING,
                f"Не удалось сохранить сессию источника {config.key}: {exc}",
            )

    async def _fetch_and_analyze(
        self,
        url: str,
        depth: int,
        config: SourceConfig,
        delay: float,
    ) -> _Outcome:
        assert self._http is not None and self._browser is not None
        assert self._robots is not None and self._cache is not None

        if config.obey_robots and not await self._robots.is_allowed(url):
            return _Outcome(requested_url=url, depth=depth, skipped=True)

        outcome = _Outcome(requested_url=url, depth=depth)
        try:
            await self._limiter.wait(url, delay)
            host = root_domain(urlsplit(url).netloc)
            use_browser = config.mode == FetchMode.BROWSER.value or (
                config.mode == FetchMode.AUTO.value and host in self._browser_hosts
            )
            result = None
            try:
                if use_browser:
                    result = await self._browser.fetch(url, session_key=config.key)
                else:
                    result = await self._http.fetch(url)
            except FetchError as exc:
                if config.mode == FetchMode.AUTO.value and not use_browser:
                    result = await self._browser.fetch(url, session_key=config.key)
                    self._browser_hosts.add(host)
                else:
                    outcome.error = str(exc)
                    return outcome

            items = extract_items(result.html, result.final_url, config.selectors)
            if (
                config.mode == FetchMode.AUTO.value
                and result.mode == FetchMode.HTTP.value
                and (
                    page_needs_browser(result.html, len(items))
                    or (result.status_code in {403, 429, 503} and not items)
                )
            ):
                try:
                    browser_result = await self._browser.fetch(url, session_key=config.key)
                    browser_items = extract_items(
                        browser_result.html,
                        browser_result.final_url,
                        config.selectors,
                    )
                    if browser_result.status_code < 400 and (
                        browser_items or len(browser_result.html) > len(result.html) * 1.2
                    ):
                        result = browser_result
                        items = browser_items
                        self._browser_hosts.add(host)
                except FetchError as exc:
                    outcome.warnings.append(f"Playwright fallback failed for {url}: {exc}")

            outcome.final_url = result.final_url
            outcome.status_code = result.status_code
            outcome.fetch_mode = result.mode
            outcome.items = items
            outcome.links = extract_links(result.html, result.final_url)
            if result.html:
                if result.status_code < 400:
                    raw_path, digest = await self._cache.save(result.html)
                    outcome.raw_path = raw_path
                    outcome.content_hash = digest
                else:
                    outcome.content_hash = self._cache.content_hash(result.html)
            if result.status_code >= 400:
                outcome.error = f"HTTP {result.status_code}"
            return outcome
        except Exception as exc:
            logger.exception("Unexpected error while processing %s", url)
            outcome.error = f"{type(exc).__name__}: {exc}"
            return outcome

    async def _persist_batch(
        self,
        outcomes: list[_Outcome],
        config: SourceConfig,
        source_id: int,
        matcher: KeywordMatcher,
        dedupe: DedupeTracker,
        industry_classifier: IndustryClassifier,
    ) -> None:
        pages_delta = 0
        items_delta = 0
        errors_delta = 0
        messages: list[tuple[str, str]] = []

        async with self.session_factory() as session:
            runs = RunRepository(session)
            pages = PageRepository(session)
            items_repo = ItemRepository(session)
            contacts_repo = ContactRepository(session)

            for outcome in outcomes:
                for warning in outcome.warnings:
                    messages.append((LogLevel.WARNING.value, warning))
                if outcome.skipped:
                    continue
                if outcome.final_url is None:
                    errors_delta += 1
                    error_text = outcome.error or "unknown error"
                    messages.append(
                        (
                            LogLevel.ERROR.value,
                            f"Ошибка загрузки {outcome.requested_url}: {error_text}",
                        )
                    )
                    continue

                page = Page(
                    run_id=self.run_id,
                    source_id=source_id,
                    url=outcome.requested_url,
                    final_url=outcome.final_url,
                    status_code=outcome.status_code,
                    fetch_mode=outcome.fetch_mode,
                    depth=outcome.depth,
                    content_hash=outcome.content_hash,
                    raw_path=outcome.raw_path,
                    is_relevant=False,
                )
                await pages.add(page)
                pages_delta += 1

                if outcome.error:
                    errors_delta += 1
                    messages.append(
                        (
                            LogLevel.WARNING.value,
                            f"Страница {outcome.requested_url}: {outcome.error}",
                        )
                    )
                    continue

                new_items: list[Item] = []
                for extracted in outcome.items:
                    item = self._build_item(extracted, page, source_id, matcher, dedupe)
                    if item is not None:
                        new_items.append(item)

                if new_items:
                    page.is_relevant = True
                    await items_repo.bulk_add(new_items)
                    industry_links: list[ItemIndustry] = []
                    contact_rows: list[Contact] = []
                    contact_matched: dict[int, list[int]] = {}
                    for item in new_items:
                        matched_ids = industry_classifier.match(
                            item.name,
                            item.description,
                            item.characteristics,
                        )
                        for industry_id in matched_ids:
                            industry_links.append(
                                ItemIndustry(item_id=item.id, industry_id=industry_id)
                            )
                        for contact in self._contacts_from_item(item):
                            contact_rows.append(contact)
                            contact_matched[id(contact)] = matched_ids
                    if industry_links:
                        await items_repo.bulk_add_industry_links(industry_links)
                    if contact_rows:
                        added_contacts = await contacts_repo.add_unique(contact_rows)
                        for contact in added_contacts:
                            for industry_id in contact_matched.get(id(contact), []):
                                session.add(
                                    ContactIndustry(
                                        contact_id=contact.id,
                                        industry_id=industry_id,
                                    )
                                )
                    items_delta += len(new_items)

            await session.commit()
            if pages_delta or items_delta or errors_delta:
                await runs.add_stats(
                    self.run_id,
                    pages=pages_delta,
                    items=items_delta,
                    errors=errors_delta,
                )

        self._pages += pages_delta
        self._items += items_delta
        self._errors += errors_delta

        for level, message in messages:
            await self._log(level, message)

        if pages_delta or items_delta or errors_delta:
            await self.events.publish(
                self.run_id,
                "progress",
                {
                    "source_key": config.key,
                    "pages_processed": self._pages,
                    "items_found": self._items,
                    "errors_count": self._errors,
                },
            )

    @staticmethod
    def _contacts_from_item(item: Item) -> list[Contact]:
        rows: list[Contact] = []
        for email in item.emails or []:
            rows.append(
                Contact(
                    run_id=item.run_id,
                    company_id=None,
                    email=email,
                    phone=None,
                    source_type="product",
                    source_url=item.url,
                    context_name=item.name,
                )
            )
        for phone in item.phones or []:
            rows.append(
                Contact(
                    run_id=item.run_id,
                    company_id=None,
                    email=None,
                    phone=phone,
                    source_type="product",
                    source_url=item.url,
                    context_name=item.name,
                )
            )
        return rows

    def _build_item(
        self,
        extracted: ExtractedItem,
        page: Page,
        source_id: int,
        matcher: KeywordMatcher,
        dedupe: DedupeTracker,
    ) -> Item | None:
        name = clean_text(extracted.name) or None
        article = normalize_article(extracted.article)
        description = clean_text(extracted.description)
        if len(description) > 5000:
            description = description[:5000].rstrip() + "…"
        description_value = description or None

        characteristics: dict[str, str] = {}
        for key, value in (extracted.characteristics or {}).items():
            clean_key = clean_text(str(key)).rstrip(":")
            clean_value = clean_text(str(value))
            if clean_key and clean_value and len(clean_key) <= 120 and len(clean_value) <= 500:
                characteristics[clean_key] = clean_value

        emails = list(
            dict.fromkeys(
                email
                for email in (
                    *(extracted.emails or []),
                    *extract_emails(extracted.description or ""),
                )
                if email
            )
        )
        phones = list(
            dict.fromkeys(
                phone
                for phone in (
                    *(normalize_phone(raw) for raw in (extracted.phones or [])),
                    *(extract_phones(extracted.description or "")),
                )
                if phone
            )
        )

        match = matcher.match(name, description_value, characteristics)
        if not match.keywords:
            return None
        if dedupe.is_duplicate(name, article):
            return None
        dedupe.add(name, article)

        return Item(
            run_id=self.run_id,
            source_id=source_id,
            page_id=page.id,
            url=extracted.url or page.final_url or page.url,
            name=name,
            article=article,
            email=emails[0] if emails else None,
            phone=phones[0] if phones else None,
            emails=emails,
            phones=phones,
            description=description_value,
            characteristics=characteristics,
            keywords=match.keywords,
            score=match.score,
        )

    # ------------------------------------------------------------------ helpers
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

    async def _add_errors(self, count: int) -> None:
        if count <= 0:
            return
        async with self.session_factory() as session:
            await RunRepository(session).add_stats(self.run_id, errors=count)
        self._errors += count
        await self.events.publish(
            self.run_id,
            "progress",
            {
                "pages_processed": self._pages,
                "items_found": self._items,
                "errors_count": self._errors,
            },
        )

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
        self,
        status: RunStatus,
        *,
        error_message: str | None = None,
    ) -> None:
        try:
            async with self.session_factory() as session:
                await RunRepository(session).finish(
                    self.run_id,
                    status,
                    error_message=error_message,
                )
        except Exception:
            logger.exception("Failed to finish run %s", self.run_id)

        payload: dict[str, Any] = {
            "status": status.value,
            "pages_processed": self._pages,
            "items_found": self._items,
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
