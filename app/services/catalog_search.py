import asyncio
import gzip
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup

from app.parser.normalize import clean_text, normalize_phone
from app.services.checko import normalize_website, website_domain

PRODUCTCENTER_BASE = "https://productcenter.ru"
PROIZVODITEL_BASE = "https://xn--b1aedfedwrdfl5a6k.xn--p1ai"
MAX_CATALOG_COMPANIES = 50

# Соответствие кодов ОКВЭД-2 ключевым словам для каталогов без поиска по ОКВЭД.
OKVED_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("23.20", ("огнеупор",)),
    ("24.42", ("алюмин",)),
    ("46.72", ("металлопрокат",)),
)

_TRANSLIT: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "(?:e|ie)",
    "ё": "(?:e|io)",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "(?:i|y)",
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
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ъ": "",
    "ы": "(?:y|yi)",
    "ь": "",
    "э": "e",
    "ю": "(?:iu|yu)",
    "я": "(?:ia|ya)",
}

_EXCLUDED_SITE_HOSTS = {
    "t.me",
    "telegram.me",
    "vk.com",
    "ok.ru",
    "youtube.com",
    "youtu.be",
    "zen.yandex.ru",
    "dzen.ru",
    "rutube.ru",
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "xn----7sbbagdr2anf9afggidws9k.xn--p1ai",
}


class CatalogSearchError(RuntimeError):
    pass


def keywords_for_okved(
    okved_codes: Iterable[str], extra_keywords: Iterable[str] = ()
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        value = term.strip().lower()
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
            result.append(value)

    for keyword in extra_keywords:
        add(str(keyword))
    for code in okved_codes:
        normalized = str(code).strip()
        for prefix, keywords in OKVED_KEYWORDS:
            if normalized.startswith(prefix):
                for keyword in keywords:
                    add(keyword)
    return result


def _keyword_patterns(keywords: Iterable[str]) -> list[re.Pattern[str]]:
    patterns: list[re.Pattern[str]] = []
    for keyword in keywords:
        words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", keyword.casefold())
        if not words:
            continue
        parts: list[str] = []
        for word in words:
            piece = "".join(_TRANSLIT.get(char, re.escape(char)) for char in word)
            parts.append(piece)
        patterns.append(re.compile(r"[-_/]*".join(parts), re.IGNORECASE))
    return patterns


def _search_group(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def _emails_from_soup(soup: BeautifulSoup) -> list[str]:
    emails: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href"))
        if href.lower().startswith("mailto:"):
            address = href[7:].split("?", 1)[0].strip().lower()
            if "@" in address and address not in emails:
                emails.append(address)
    return emails


def _phones_from_soup(soup: BeautifulSoup, text: str) -> list[str]:
    phones: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href"))
        if href.lower().startswith("tel:"):
            normalized = normalize_phone(href[4:])
            value = normalized or href[4:].strip()
            if value and value not in phones:
                phones.append(value)
    if not phones:
        match = re.search(r"Телефон[:\s]*([0-9+()\-,;\s]{5,120})", text)
        if match:
            for part in re.split(r"[,;]", match.group(1)):
                cleaned = part.strip()
                if not cleaned:
                    continue
                normalized = normalize_phone(cleaned)
                digits = re.sub(r"\D", "", cleaned)
                phone_value: str | None = normalized or (
                    cleaned if len(digits) >= 7 else None
                )
                if phone_value and phone_value not in phones:
                    phones.append(phone_value)
    return phones


def _external_website(soup: BeautifulSoup, page_url: str) -> str | None:
    page_host = urlsplit(page_url).hostname or ""
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href")).strip()
        if not href.startswith(("http://", "https://")):
            continue
        host = (urlsplit(href).hostname or "").lower().removeprefix("www.")
        if not host or host == page_host:
            continue
        if host in {"xn--b1aedfedwrdfl5a6k.xn--p1ai"} or "productcenter.ru" in host:
            continue
        if any(
            host == excluded or host.endswith(f".{excluded}")
            for excluded in _EXCLUDED_SITE_HOSTS
        ):
            continue
        return normalize_website(href)
    return None


async def _fetch_sitemap_text(client: httpx.AsyncClient, url: str) -> str:
    try:
        response = await client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise CatalogSearchError(f"Не удалось загрузить sitemap {url}: {exc}") from exc
    data = response.content
    if data[:2] == b"\x1f\x8b":
        try:
            data = gzip.decompress(data)
        except OSError as exc:
            raise CatalogSearchError(f"Не удалось распаковать sitemap {url}") from exc
    return data.decode("utf-8", errors="ignore")


async def _gather_limited(
    coros: list[Any], limit: int = 5
) -> list[Any]:
    semaphore = asyncio.Semaphore(max(1, limit))

    async def run_coro(coro: Any) -> Any:
        async with semaphore:
            try:
                return await coro
            except Exception:
                return None

    return list(await asyncio.gather(*(run_coro(coro) for coro in coros)))


def _match_keywords(url: str, patterns: list[re.Pattern[str]]) -> bool:
    path = urlsplit(url).path
    return any(pattern.search(path) for pattern in patterns)


async def _parse_productcenter_card(
    client: httpx.AsyncClient, url: str
) -> dict[str, Any] | None:
    try:
        response = await client.get(url)
        if response.status_code >= 400:
            return None
    except httpx.HTTPError:
        return None
    soup = BeautifulSoup(response.text, "lxml")
    h1 = soup.find("h1")
    name = clean_text(h1.get_text(" ")) if h1 is not None else ""
    if not name and soup.title is not None:
        name = clean_text(soup.title.get_text(" "))
    if not name:
        return None
    text = clean_text(soup.get_text(" ", strip=True))
    title = clean_text(soup.title.get_text(" ")) if soup.title is not None else ""

    website = None
    site_match = re.search(
        r"Официальный сайт[:\s]+(?:https?://)?([a-z0-9][a-z0-9.-]+\.[a-z]{2,})",
        text,
        re.IGNORECASE,
    )
    if site_match is None:
        site_match = re.search(
            r"сайт[:\s]+(?:https?://)?([a-z0-9][a-z0-9.-]+\.[a-z]{2,})",
            text,
            re.IGNORECASE,
        )
    if site_match:
        website = normalize_website(site_match.group(1))
    if website is None:
        website = _external_website(soup, url)

    city = None
    city_match = re.search(r"г\.\s*([^,.<]+)", title)
    if city_match:
        city = clean_text(city_match.group(1)) or None

    segment = urlsplit(url).path.strip("/").split("/")
    external_id = segment[1] if len(segment) > 1 else url
    emails = _emails_from_soup(soup)
    phones = _phones_from_soup(soup, text)
    inn = _search_group(r"ИНН[:\s]*(\d{10,12})", text)
    ogrn = _search_group(r"ОГРН[:\s]*(\d{13,15})", text)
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
        "city": city[:255] if city else None,
        "address": None,
        "website": website,
        "website_domain": website_domain(website),
        "emails": emails,
        "phones": phones,
        "origin": {
            "provider": "productcenter",
            "external_id": external_id,
            "url": url,
        },
    }


async def search_productcenter(
    client: httpx.AsyncClient,
    keywords: Iterable[str],
    *,
    max_companies: int = MAX_CATALOG_COMPANIES,
) -> list[dict[str, Any]]:
    patterns = _keyword_patterns(keywords)
    if not patterns:
        return []
    sitemap_url = f"{PRODUCTCENTER_BASE}/sitemaps/sitemap-producers.xml.gz"
    text = await _fetch_sitemap_text(client, sitemap_url)
    locs = re.findall(r"<loc>([^<]+)</loc>", text)
    producer_urls: list[str] = []
    seen: set[str] = set()
    for loc in locs:
        path = urlsplit(loc).path
        if not re.match(r"^/producers/\d+/[^/]+/?$", path):
            continue
        if not _match_keywords(loc, patterns):
            continue
        if loc not in seen:
            seen.add(loc)
            producer_urls.append(loc)
    producer_urls = producer_urls[:max_companies]
    results = await _gather_limited(
        [_parse_productcenter_card(client, url) for url in producer_urls]
    )
    return [item for item in results if isinstance(item, dict)]


async def _parse_proizvoditel_card(
    client: httpx.AsyncClient, url: str
) -> dict[str, Any] | None:
    try:
        response = await client.get(url)
        if response.status_code >= 400:
            return None
    except httpx.HTTPError:
        return None
    soup = BeautifulSoup(response.text, "lxml")
    h1 = soup.find("h1")
    name = clean_text(h1.get_text(" ")) if h1 is not None else ""
    if not name and soup.title is not None:
        name = clean_text(soup.title.get_text(" ").split(":", 1)[0])
    if not name:
        return None
    text = clean_text(soup.get_text(" ", strip=True))
    title = clean_text(soup.title.get_text(" ")) if soup.title is not None else ""
    city = None
    city_match = re.match(r"^[^,]+,\s*([^:]+):", title)
    if city_match:
        city = clean_text(city_match.group(1)) or None

    slug = urlsplit(url).path.rstrip("/").split("/")[-1]
    website = _external_website(soup, url)
    emails = _emails_from_soup(soup)
    phones = _phones_from_soup(soup, text)
    inn = _search_group(r"ИНН[:\s]*(\d{10,12})", text)
    ogrn = _search_group(r"ОГРН[:\s]*(\d{13,15})", text)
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
        "city": city[:255] if city else None,
        "address": None,
        "website": website,
        "website_domain": website_domain(website),
        "emails": emails,
        "phones": phones,
        "origin": {
            "provider": "proizvoditel_rf",
            "external_id": slug,
            "url": url,
        },
    }


async def search_proizvoditel_rf(
    client: httpx.AsyncClient,
    keywords: Iterable[str],
    *,
    max_companies: int = MAX_CATALOG_COMPANIES,
) -> list[dict[str, Any]]:
    patterns = _keyword_patterns(keywords)
    if not patterns:
        return []
    index_url = f"{PROIZVODITEL_BASE}/sitemap.xml"
    index_text = await _fetch_sitemap_text(client, index_url)
    page_urls = re.findall(r"<loc>([^<]+)</loc>", index_text)
    nested_pages = [
        url for url in page_urls if f"{PROIZVODITEL_BASE}/sitemap.xml?page=" in url
    ]

    async def fetch_locs(url: str) -> list[str]:
        try:
            content = await _fetch_sitemap_text(client, url)
        except CatalogSearchError:
            return []
        return re.findall(r"<loc>([^<]+)</loc>", content)

    page_results = await _gather_limited(
        [fetch_locs(url) for url in nested_pages], limit=4
    )
    locs: list[str] = []
    for item in page_results:
        if isinstance(item, list):
            locs.extend(item)
    if not locs:
        locs = page_urls

    producer_urls: list[str] = []
    seen: set[str] = set()
    for loc in locs:
        path = urlsplit(loc).path
        if not path.startswith("/producer/"):
            continue
        if not _match_keywords(loc, patterns):
            continue
        if loc not in seen:
            seen.add(loc)
            producer_urls.append(loc)
    producer_urls = producer_urls[:max_companies]
    results = await _gather_limited(
        [_parse_proizvoditel_card(client, url) for url in producer_urls], limit=5
    )
    return [item for item in results if isinstance(item, dict)]


def create_catalog_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        },
    )
