from app.parser.normalize.text import clean_text


def _name_key(name: str | None) -> str:
    if not name:
        return ""
    return clean_text(name).casefold()


class DedupeTracker:
    """In-memory deduplication for a single source within one run."""

    def __init__(self) -> None:
        self._articles: set[str] = set()
        self._names: set[str] = set()

    def is_duplicate(self, name: str | None, article: str | None) -> bool:
        article_key = clean_text(article).casefold() if article else ""
        name_key = _name_key(name)
        if article_key and article_key in self._articles:
            return True
        if name_key and len(name_key) >= 4 and name_key in self._names:
            return True
        return False

    def add(self, name: str | None, article: str | None) -> None:
        if article:
            self._articles.add(clean_text(article).casefold())
        name_key = _name_key(name)
        if name_key and len(name_key) >= 4:
            self._names.add(name_key)
