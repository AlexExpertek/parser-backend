from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from app.db.enums import LogLevel
from app.services.catalog_search import (
    normalize_keywords,
    search_productcenter,
    search_proizvoditel_rf,
)
from app.services.checko import (
    CheckoClient,
    parse_checko_search_record,
    website_domain,
)
from app.services.google_search import (
    GoogleSearchClient,
    build_google_query,
    google_result_allowed,
    parse_google_site_card,
)
from app.services.site_parsing import create_site_http_client


class ProviderStatus(Enum):
    COMPLETED = "completed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class ProviderSearchParams:
    okved_codes: list[str]
    regions: list[str]
    active_only: bool
    keywords: list[str]


class CompanyProviderContext(Protocol):
    async def log(self, level: LogLevel | str, message: str) -> None: ...

    async def save_companies(
        self,
        records: list[dict[str, Any]],
        provider: str,
        matched_okved: str | None,
    ) -> tuple[int, int]: ...

    async def add_stats(
        self,
        *,
        pages: int = 0,
        items: int = 0,
        errors: int = 0,
    ) -> None: ...

    async def publish_progress(self, provider: str) -> None: ...

    async def is_cancelled(self) -> bool: ...

    def register_pages(self, count: int = 1) -> None: ...

    def register_companies(self, count: int) -> None: ...


class CompanyProvider(Protocol):
    name: str

    async def search(
        self,
        ctx: CompanyProviderContext,
        params: ProviderSearchParams,
        checko: CheckoClient,
        google: GoogleSearchClient,
    ) -> ProviderStatus: ...


class CheckoProvider:
    name = "checko"

    async def search(
        self,
        ctx: CompanyProviderContext,
        params: ProviderSearchParams,
        checko: CheckoClient,
        google: GoogleSearchClient,
    ) -> ProviderStatus:
        await ctx.log(LogLevel.INFO, "Провайдер: Чекко API")
        region_options: list[str | None] = list(params.regions) if params.regions else [None]
        for okved in params.okved_codes:
            for region_code in region_options:
                if await ctx.is_cancelled():
                    return ProviderStatus.CANCELLED
                label = f"ОКВЭД {okved}"
                if region_code:
                    label = f"{label}, регион {region_code}"
                await ctx.log(LogLevel.INFO, f"Чекко: поиск по {label}")
                page = 1
                while True:
                    total_pages = 1
                    page_method = getattr(checko, "search_by_okved_page", None)
                    if callable(page_method):
                        page_result = await page_method(
                            okved,
                            region=region_code,
                            active_only=params.active_only,
                            page=page,
                        )
                        raw_records = page_result.records
                        total_pages = max(1, page_result.total_pages)
                    else:
                        raw_records = await checko.search_by_okved(
                            okved,
                            region=region_code,
                            active_only=params.active_only,
                        )
                    parsed = [
                        item
                        for record in raw_records
                        if (item := parse_checko_search_record(record)) is not None
                    ]
                    linked_new, updated = await ctx.save_companies(
                        parsed, self.name, matched_okved=okved
                    )
                    ctx.register_pages(1)
                    ctx.register_companies(linked_new)
                    await ctx.add_stats(pages=1, items=linked_new)
                    await ctx.publish_progress(self.name)
                    await ctx.log(
                        LogLevel.INFO,
                        f"Чекко: {label} (стр. {page}/{total_pages}) — найдено "
                        f"{len(raw_records)}, новых компаний: {linked_new}, "
                        f"обновлено: {updated}",
                    )
                    if page >= total_pages or not raw_records:
                        break
                    page += 1
                    if await ctx.is_cancelled():
                        return ProviderStatus.CANCELLED
        return ProviderStatus.COMPLETED


class CatalogProvider:
    def __init__(self, name: str, title: str) -> None:
        self.name = name
        self.title = title

    async def search(
        self,
        ctx: CompanyProviderContext,
        params: ProviderSearchParams,
        checko: CheckoClient,
        google: GoogleSearchClient,
    ) -> ProviderStatus:
        keywords = normalize_keywords(params.keywords)
        if not keywords:
            await ctx.log(
                LogLevel.WARNING,
                f"Провайдер {self.name}: не указаны ключевые слова для каталога",
            )
            return ProviderStatus.SKIPPED
        await ctx.log(
            LogLevel.INFO,
            f"Провайдер: {self.title} (ключевые слова: {', '.join(keywords)})",
        )
        async with create_site_http_client() as client:
            if self.name == "productcenter":
                companies = await search_productcenter(client, keywords)
            else:
                companies = await search_proizvoditel_rf(client, keywords)
        linked_new, updated = await ctx.save_companies(
            companies, self.name, matched_okved=None
        )
        ctx.register_pages(1)
        ctx.register_companies(linked_new)
        await ctx.add_stats(pages=1, items=linked_new)
        await ctx.publish_progress(self.name)
        await ctx.log(
            LogLevel.INFO,
            f"{self.title}: найдено {len(companies)}, "
            f"новых компаний: {linked_new}, обновлено: {updated}",
        )
        return ProviderStatus.COMPLETED


class GoogleProvider:
    name = "google"

    async def search(
        self,
        ctx: CompanyProviderContext,
        params: ProviderSearchParams,
        checko: CheckoClient,
        google: GoogleSearchClient,
    ) -> ProviderStatus:
        keywords = normalize_keywords(params.keywords)
        if not keywords:
            await ctx.log(
                LogLevel.WARNING,
                "Провайдер Google: не указаны ключевые слова для поиска",
            )
            return ProviderStatus.SKIPPED
        await ctx.log(
            LogLevel.INFO,
            f"Провайдер: Google (ключевые слова: {', '.join(keywords)})",
        )
        seen_domains: set[str] = set()
        async with create_site_http_client() as site_client:
            for keyword in keywords:
                if await ctx.is_cancelled():
                    return ProviderStatus.CANCELLED
                query = build_google_query(keyword)
                await ctx.log(LogLevel.INFO, f"Google: поиск по запросу «{query}»")
                search_results = await google.search(query)

                candidates: list[tuple[str, dict[str, Any]]] = []
                pending_domains: set[str] = set()
                for result in search_results:
                    link = str(result.get("link") or "").strip()
                    domain = website_domain(link)
                    if not domain or not google_result_allowed(domain):
                        continue
                    if domain in seen_domains or domain in pending_domains:
                        continue
                    pending_domains.add(domain)
                    candidates.append((domain, result))

                companies: list[dict[str, Any]] = []
                if candidates:
                    parsed_cards = await asyncio.gather(
                        *(
                            parse_google_site_card(site_client, item)
                            for _, item in candidates
                        )
                    )
                    for (domain, _), parsed in zip(candidates, parsed_cards, strict=True):
                        if isinstance(parsed, dict):
                            seen_domains.add(domain)
                            companies.append(parsed)

                linked_new, updated = await ctx.save_companies(
                    companies, self.name, matched_okved=None
                )
                ctx.register_pages(1)
                ctx.register_companies(linked_new)
                await ctx.add_stats(pages=1, items=linked_new)
                await ctx.publish_progress(self.name)
                await ctx.log(
                    LogLevel.INFO,
                    f"Google: «{keyword}» — результатов {len(search_results)}, "
                    f"новых компаний: {linked_new}, обновлено: {updated}",
                )
        return ProviderStatus.COMPLETED


COMPANY_PROVIDERS: dict[str, CompanyProvider] = {
    "checko": CheckoProvider(),
    "productcenter": CatalogProvider("productcenter", "ProductCenter"),
    "proizvoditel_rf": CatalogProvider("proizvoditel_rf", "Производитель.рф"),
    "google": GoogleProvider(),
}
