import asyncio
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from app.parser.fetch.base import DEFAULT_USER_AGENT


class RobotsPolicy:
    """Per-origin robots.txt cache. Fails open if robots.txt is unavailable."""

    def __init__(self, user_agent: str = DEFAULT_USER_AGENT, timeout: float = 10.0) -> None:
        self.user_agent = user_agent
        self._client = httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self._cache: dict[str, RobotFileParser | None] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def _load(self, origin: str) -> RobotFileParser | None:
        try:
            response = await self._client.get(f"{origin}/robots.txt")
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        parser = RobotFileParser()
        parser.set_url(f"{origin}/robots.txt")
        parser.parse(response.text.splitlines())
        return parser

    async def _get_parser(self, origin: str) -> RobotFileParser | None:
        if origin in self._cache:
            return self._cache[origin]
        lock = self._locks.setdefault(origin, asyncio.Lock())
        async with lock:
            if origin not in self._cache:
                self._cache[origin] = await self._load(origin)
            return self._cache[origin]

    async def is_allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
        parser = await self._get_parser(origin)
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)

    async def close(self) -> None:
        await self._client.aclose()
