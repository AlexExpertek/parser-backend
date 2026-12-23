from typing import Protocol

from app.parser.models import FetchResult

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 ParserBot/0.1"
)


class Fetcher(Protocol):
    async def fetch(self, url: str) -> FetchResult: ...

    async def close(self) -> None: ...
