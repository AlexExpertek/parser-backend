from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class ExtractedItem:
    url: str
    name: str | None = None
    article: str | None = None
    description: str | None = None
    characteristics: dict[str, Any] = field(default_factory=dict)
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)


@dataclass(slots=True)
class KeywordMatch:
    keywords: list[str] = field(default_factory=list)
    score: float = 0.0


@dataclass(slots=True)
class FetchResult:
    url: str
    final_url: str
    status_code: int
    html: str
    mode: str
