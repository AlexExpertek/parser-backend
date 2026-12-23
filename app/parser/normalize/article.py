import re

from app.parser.normalize.text import clean_text

ARTICLE_LABEL_RE = re.compile(
    r"(?:артикул|код\s+товара|sku|каталожный\s+номер)\s*[:№#]?\s*([A-Za-zА-Яа-я0-9][A-Za-zА-Яа-я0-9._\-/]{1,60})",
    re.IGNORECASE,
)


def normalize_article(raw: str | None) -> str | None:
    if not raw:
        return None
    article = clean_text(raw).strip(" :;.,")
    return article.upper() if article else None


def find_article_in_text(text: str | None) -> str | None:
    if not text:
        return None
    match = ARTICLE_LABEL_RE.search(text)
    if not match:
        return None
    return normalize_article(match.group(1))
