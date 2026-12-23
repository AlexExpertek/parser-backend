import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.parser.normalize.text import canonicalize_url, root_domain

DEFAULT_ASSET_RE = re.compile(
    r"\.(?:pdf|zip|rar|7z|docx?|xlsx?|pptx?|jpe?g|png|gif|svg|webp|ico|mp4|mp3|avi|mov)"
    r"(?:\?|$)",
    re.IGNORECASE,
)


def _compile(patterns: list[str]) -> list[re.Pattern[str]]:
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(pattern, re.IGNORECASE))
        except re.error:
            continue
    return compiled


class LinkFilter:
    def __init__(
        self,
        base_url: str,
        start_urls: list[str],
        include_patterns: list[str],
        exclude_patterns: list[str],
        product_link_patterns: list[str],
    ) -> None:
        self.allowed_roots = {
            root_domain(urlsplit(url).netloc.lower())
            for url in [base_url, *start_urls]
            if urlsplit(url).netloc
        }
        self.include = _compile(include_patterns)
        self.exclude = _compile(exclude_patterns)
        self.product = _compile(product_link_patterns)

    def accept(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
            return False
        if root_domain(parts.netloc.lower()) not in self.allowed_roots:
            return False
        if DEFAULT_ASSET_RE.search(parts.path):
            return False
        if any(pattern.search(url) for pattern in self.exclude):
            return False
        if self.include and not any(pattern.search(url) for pattern in self.include):
            return False
        return True

    def is_product_link(self, url: str) -> bool:
        return bool(self.product) and any(pattern.search(url) for pattern in self.product)


def extract_links(html: str, page_url: str) -> list[str]:
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    links: list[str] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        if not isinstance(href, str):
            continue
        href = href.strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        canonical = canonicalize_url(href, page_url)
        if canonical and canonical not in seen:
            seen.add(canonical)
            links.append(canonical)
    return links
