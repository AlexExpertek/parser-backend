from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from redis.asyncio import Redis

from app.core.config import Settings


class CheckoError(RuntimeError):
    pass


class CheckoConfigError(CheckoError):
    pass


class CheckoQuotaError(CheckoError):
    pass


class CheckoApiError(CheckoError):
    pass


@dataclass(slots=True)
class CheckoSearchPage:
    records: list[dict[str, Any]]
    page: int
    total_pages: int


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_list(value: Any) -> list[str]:
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            text = _clean(item)
            if text and text not in result:
                result.append(text)
        return result
    text = _clean(value)
    return [text] if text else []


def normalize_website(value: str | None) -> str | None:
    text = _clean(value)
    if not text:
        return None
    if not text.startswith(("http://", "https://")):
        text = f"https://{text}"
    return text


def website_domain(value: str | None) -> str | None:
    text = normalize_website(value)
    if not text:
        return None
    try:
        host = urlsplit(text).hostname
    except ValueError:
        return None
    if not host:
        return None
    return host.lower().removeprefix("www.")


def _split_person_name(value: str) -> tuple[str | None, str | None]:
    parts = value.strip().split()
    if not parts:
        return None, None
    return parts[0], " ".join(parts[1:]) or None


def _origin(provider: str, external_id: str | None, url: str | None) -> dict[str, Any]:
    return {"provider": provider, "external_id": external_id, "url": url}


def parse_checko_search_record(record: dict[str, Any]) -> dict[str, Any] | None:
    inn = _clean(record.get("ИНН"))
    ogrn = _clean(record.get("ОГРН"))
    name = _clean(record.get("НаимСокр")) or _clean(record.get("НаимПолн"))
    if not name and not inn:
        return None
    if not name:
        name = f"Компания ИНН {inn}"
    region_code = _clean(record.get("РегионКод"))
    status = _clean(record.get("Статус"))
    okved_main = _clean(record.get("ОКВЭД"))
    return {
        "inn": inn,
        "ogrn": ogrn,
        "name": name[:500],
        "full_name": (_clean(record.get("НаимПолн")) or None),
        "status": status[:120] if status else None,
        "okved_main": okved_main[:20] if okved_main else None,
        "region_code": region_code[:10] if region_code else None,
        "address": _clean(record.get("ЮрАдрес")),
        "origin": _origin(
            "checko",
            inn or ogrn,
            f"https://checko.ru/company/{inn}" if inn else None,
        ),
    }


def parse_checko_company_details(data: dict[str, Any]) -> dict[str, Any]:
    inn = _clean(data.get("ИНН"))
    ogrn = _clean(data.get("ОГРН"))

    status_block = data.get("Статус")
    status = None
    if isinstance(status_block, dict):
        status = _clean(status_block.get("Наим")) or _clean(status_block.get("Код"))
    elif status_block is not None:
        status = _clean(status_block)

    okved_block = data.get("ОКВЭД")
    okved_main = None
    if isinstance(okved_block, dict):
        okved_main = _clean(okved_block.get("Код"))
    elif okved_block is not None:
        okved_main = _clean(okved_block)
    okved_codes: list[str] = [okved_main] if okved_main else []
    extra_okved = data.get("ОКВЭДДоп")
    if isinstance(extra_okved, list):
        for item in extra_okved:
            if isinstance(item, dict):
                code = _clean(item.get("Код"))
                if code and code not in okved_codes:
                    okved_codes.append(code)

    region_block = data.get("Регион")
    region = None
    region_code = None
    if isinstance(region_block, dict):
        region = _clean(region_block.get("Наим"))
        region_code = _clean(region_block.get("Код"))
    elif region_block is not None:
        region = _clean(region_block)

    address_block = data.get("ЮрАдрес")
    city = None
    address = None
    if isinstance(address_block, dict):
        city = _clean(address_block.get("НасПункт"))
        address = _clean(address_block.get("АдресРФ"))
    elif address_block is not None:
        address = _clean(address_block)

    contacts = data.get("Контакты")
    contacts_dict = contacts if isinstance(contacts, dict) else {}
    raw_website = _clean(contacts_dict.get("ВебСайт"))
    website = normalize_website(raw_website)
    emails = _as_list(contacts_dict.get("Емэйл"))
    phones = _as_list(contacts_dict.get("Тел"))

    return {
        "inn": inn,
        "ogrn": ogrn,
        "name": (_clean(data.get("НаимСокр")) or _clean(data.get("НаимПолн")) or "")[:500],
        "full_name": _clean(data.get("НаимПолн")),
        "status": status[:120] if status else None,
        "okved_main": okved_main[:20] if okved_main else None,
        "okved_codes": [code[:20] for code in okved_codes],
        "region": region[:255] if region else None,
        "region_code": region_code[:10] if region_code else None,
        "city": city[:255] if city else None,
        "address": address,
        "website": website,
        "website_domain": website_domain(website),
        "emails": [email[:320] for email in emails],
        "phones": [phone[:64] for phone in phones],
        "origin": _origin(
            "checko",
            inn or ogrn,
            f"https://checko.ru/company/{inn}" if inn else None,
        ),
    }


def merge_origin(
    origins: list[dict[str, Any]] | None, new_origin: dict[str, Any]
) -> list[dict[str, Any]]:
    result = [dict(item) for item in (origins or []) if isinstance(item, dict)]
    provider = new_origin.get("provider")
    external_id = new_origin.get("external_id")
    url = new_origin.get("url")
    for item in result:
        if (
            item.get("provider") == provider
            and item.get("external_id") == external_id
            and item.get("url") == url
        ):
            return result
    result.append({k: v for k, v in new_origin.items() if v is not None})
    return result


class CheckoClient:
    def __init__(self, settings: Settings, redis: Redis | None = None) -> None:
        self.settings = settings
        self.redis = redis
        self._client = httpx.AsyncClient(
            base_url=settings.checko_base_url.rstrip("/"),
            timeout=20.0,
            headers={"User-Agent": "ParserBackend/0.1"},
        )

    async def close(self) -> None:
        await self._client.aclose()

    @property
    def quota_key(self) -> str:
        return f"checko:requests:{datetime.now(UTC).date().isoformat()}"

    def _api_key(self) -> str:
        key = (self.settings.checko_api_key or "").strip()
        if not key:
            raise CheckoConfigError(
                "Checko API: не задан CHECKO_API_KEY в .env backend"
            )
        return key

    async def _used_today(self) -> int:
        if self.redis is None:
            return 0
        raw = await self.redis.get(self.quota_key)
        try:
            return int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            return 0

    async def _ensure_quota(self) -> None:
        if await self._used_today() >= self.settings.checko_daily_limit:
            raise CheckoQuotaError(
                "Checko API: исчерпан дневной лимит "
                f"{self.settings.checko_daily_limit} запросов. Попробуйте завтра."
            )

    async def remaining_quota(self) -> int:
        return max(0, self.settings.checko_daily_limit - await self._used_today())

    async def _consume_quota(self) -> None:
        if self.redis is None:
            return
        await self.redis.incr(self.quota_key)
        await self.redis.expire(self.quota_key, 172800)

    async def _get(self, path: str, params: dict[str, Any]) -> Any:
        api_key = self._api_key()
        await self._ensure_quota()
        query = {**params, "key": api_key}
        try:
            response = await self._client.get(path, params=query)
        except httpx.HTTPError as exc:
            raise CheckoApiError(f"Checko API недоступен: {exc}") from exc

        if response.status_code == 429:
            await self._consume_quota()
            raise CheckoQuotaError("Checko API: превышен лимит запросов (HTTP 429)")
        if response.status_code >= 400:
            raise CheckoApiError(
                f"Checko API вернул ошибку HTTP {response.status_code}"
            )
        await self._consume_quota()
        try:
            payload = response.json()
        except ValueError as exc:
            raise CheckoApiError("Checko API вернул некорректный JSON") from exc
        if not isinstance(payload, dict):
            raise CheckoApiError("Checko API вернул неожиданный ответ")
        meta = payload.get("meta")
        if isinstance(meta, dict) and meta.get("status") == "error":
            raise CheckoApiError(
                _clean(meta.get("message")) or "Checko API вернул ошибку"
            )
        return payload.get("data")

    async def search_by_okved_page(
        self,
        okved_code: str,
        *,
        region: str | None = None,
        active_only: bool = True,
        page: int = 1,
        limit: int = 100,
    ) -> CheckoSearchPage:
        params: dict[str, Any] = {
            "by": "okved",
            "obj": "org",
            "query": okved_code,
            "codes": "all",
            "page": page,
            "limit": limit,
        }
        if region:
            params["region"] = region
        if active_only:
            params["active"] = "true"
        data = await self._get("/search", params)
        if not isinstance(data, dict):
            return CheckoSearchPage(records=[], page=page, total_pages=0)
        raw_records = data.get("Записи")
        records = (
            [record for record in raw_records if isinstance(record, dict)]
            if isinstance(raw_records, list)
            else []
        )
        try:
            total_pages = int(data.get("СтрВсего") or 0)
        except (TypeError, ValueError):
            total_pages = 0
        if total_pages <= 0:
            total_pages = page if records else 0
        return CheckoSearchPage(
            records=records,
            page=page,
            total_pages=max(total_pages, page) if records else 0,
        )

    async def search_by_okved(
        self,
        okved_code: str,
        *,
        region: str | None = None,
        active_only: bool = True,
        page: int = 1,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        result = await self.search_by_okved_page(
            okved_code,
            region=region,
            active_only=active_only,
            page=page,
            limit=limit,
        )
        return result.records

    async def get_company(
        self, *, inn: str | None = None, ogrn: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if inn:
            params["inn"] = inn
        elif ogrn:
            params["ogrn"] = ogrn
        else:
            raise CheckoApiError("Checko API: нужен ИНН или ОГРН компании")
        data = await self._get("/company", params)
        return data if isinstance(data, dict) else {}


CheckoClientFactory = Callable[[Settings, Redis | None], CheckoClient]
