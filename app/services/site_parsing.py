import re

import httpx
from bs4 import BeautifulSoup

from app.parser.normalize import normalize_phone

EXCLUDED_SITE_HOSTS = {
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


def search_group(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def emails_from_soup(soup: BeautifulSoup) -> list[str]:
    emails: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor.get("href"))
        if href.lower().startswith("mailto:"):
            address = href[7:].split("?", 1)[0].strip().lower()
            if "@" in address and address not in emails:
                emails.append(address)
    return emails


def phones_from_soup(soup: BeautifulSoup, text: str) -> list[str]:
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


def create_site_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=30.0,
        follow_redirects=True,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
        },
    )
