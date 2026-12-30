from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from redis.asyncio import Redis

from app.core.config import Settings
from app.parser.normalize import clean_text
from app.services.checko import normalize_website, website_domain
from app.services.site_parsing import (
    EXCLUDED_SITE_HOSTS,
    emails_from_soup,
    phones_from_soup,
    search_group,
)


class GoogleSearchError(RuntimeError):
    pass


class GoogleConfigError(GoogleSearchError):
    pass


class GoogleQuotaError(GoogleSearchError):
    pass


class GoogleApiError(GoogleSearchError):
    pass


_EXCLUDED_GOOGLE_HOSTS = EXCLUDED_SITE_HOSTS | {
    "google.com",
    "google.ru",
    "yandex.ru",
    "ya.ru",
    "market.yandex.ru",
    "avito.ru",
    "ozon.ru",
    "wildberries.ru",
    "2gis.ru",
    "flamp.ru",
    "zoon.ru",
    "yell.ru",
    "orgpage.ru",
    "rusprofile.ru",
    "checko.ru",
    "list-org.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "pinterest.com",
    "wikipedia.org",
}


def google_result_allowed(domain: str | None) -> bool:
    if not domain:
        return False
    host = domain.strip().lower().removeprefix("www.")
    if not host or "." not in host:
        return False
    return not any(
        host == excluded or host.endswith(f".{excluded}")
        for excluded in _EXCLUDED_GOOGLE_HOSTS
    )


def build_google_query(keyword: str) -> str:
    return f"{keyword.strip()} производитель".strip()


class GoogleSearchClient:
    def __init__(self, settings: Settings, redis: Redis | None = None) -> None:
        self.settings = settings
        self.redis = redis
        self._endpoint = settings.google_base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            timeout=20.0,
            headers={"User-Agent": "ParserBackend/0.1"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    @property
    def quota_key(self) -> str:
        return f"google:requests:{datetime.now(UTC).date().isoformat()}"

    def _credentials(self) -> tuple[str, str]:
        api_key = (self.settings.google_api_key or "").strip()
        cx = (self.settings.google_cse_cx or "").strip()
        if not api_key or not cx:
            raise GoogleConfigError(
                "Google Custom Search: не заданы GOOGLE_API_KEY и GOOGLE_CSE_CX в .env backend"
            )
        return api_key, cx

    async def _used_today(self) -> int:
        if self.redis is None:
            return 0
        raw = await self.redis.get(self.quota_key)
        try:
            return int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            return 0

    async def _ensure_quota(self) -> None:
        if await self._used_today() >= self.settings.google_daily_limit:
            raise GoogleQuotaError(
                "Google Custom Search: исчерпан дневной лимит "
                f"{self.settings.google_daily_limit} запросов. Попробуйте завтра."
            )

    async def _consume_quota(self) -> None:
        if self.redis is None:
            return
        await self.redis.incr(self.quota_key)
        await self.redis.expire(self.quota_key, 172800)

    async def search(
        self,
        query: str,
        *,
        num: int = 10,
        start: int = 1,
    ) -> list[dict[str, Any]]:
        api_key, cx = self._credentials()
        await self._ensure_quota()
        params: dict[str, Any] = {
            "key": api_key,
            "cx": cx,
            "q": query,
            "num": min(max(int(num), 1), 10),
            "start": max(int(start), 1),
            "hl": "ru",
            "gl": "ru",
            "lr": "lang_ru",
        }
        try:
            response = await self._client.get(self._endpoint, params=params)
        except httpx.HTTPError as exc:
            raise GoogleApiError(f"Google Custom Search недоступен: {exc}") from exc

        if response.status_code == 429:
            await self._consume_quota()
            raise GoogleQuotaError(
                "Google Custom Search: превышен лимит запросов (HTTP 429)"
            )
        if response.status_code >= 400:
            raise GoogleApiError(
                f"Google Custom Search вернул ошибку HTTP {response.status_code}"
            )
        await self._consume_quota()
        try:
            payload = response.json()
        except ValueError as exc:
            raise GoogleApiError("Google Custom Search вернул некорректный JSON") from exc
        if not isinstance(payload, dict):
            raise GoogleApiError("Google Custom Search вернул неожиданный ответ")
        items = payload.get("items")
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict)]


async def parse_google_site_card(
    client: httpx.AsyncClient,
    result: dict[str, Any],
) -> dict[str, Any] | None:
    link = str(result.get("link") or "").strip()
    domain = website_domain(link)
    if not link or not domain or not google_result_allowed(domain):
        return None
    try:
        response = await client.get(link)
        if response.status_code >= 400:
            return None
    except httpx.HTTPError:
        return None
    soup = BeautifulSoup(response.text, "lxml")

    name = ""
    og_site = soup.find("meta", attrs={"property": "og:site_name"})
    if og_site is not None:
        name = clean_text(str(og_site.get("content") or ""))
    if not name:
        h1 = soup.find("h1")
        if h1 is not None:
            name = clean_text(h1.get_text(" "))
    if not name and soup.title is not None:
        name = clean_text(soup.title.get_text(" "))
    if not name:
        name = clean_text(str(result.get("title") or ""))
    if not name:
        return None

    text = clean_text(soup.get_text(" ", strip=True))
    scheme = urlsplit(link).scheme or "https"
    website = normalize_website(f"{scheme}://{domain}")
    emails = emails_from_soup(soup)
    phones = phones_from_soup(soup, text)
    inn = search_group(r"ИНН[:\s№]*(\d{10,12})", text)
    ogrn = search_group(r"ОГРН[:\s№]*(\d{13,15})", text)
    return {
        "inn": inn,
        "ogrn": ogrn,
        "name": name[:500],
        "full_name": name,
        "status": None,
        "okved_main": None,
        "okved_codes": [],
        "region": None,
        "region_code": None,
        "city": None,
        "address": None,
        "website": website,
        "website_domain": website_domain(website),
        "emails": emails,
        "phones": phones,
        "origin": {
            "provider": "google",
            "external_id": domain,
            "url": link,
        },
    }
