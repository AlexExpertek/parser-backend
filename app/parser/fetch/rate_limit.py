import asyncio
import time
from urllib.parse import urlsplit


class DomainRateLimiter:
    """Serializes requests per domain and enforces a minimum delay between them."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_allowed: dict[str, float] = {}

    async def wait(self, url: str, delay_seconds: float) -> None:
        if delay_seconds <= 0:
            return
        host = urlsplit(url).netloc.lower()
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = time.monotonic()
            wait_for = self._next_allowed.get(host, 0.0) - now
            if wait_for > 0:
                await asyncio.sleep(wait_for)
            self._next_allowed[host] = time.monotonic() + delay_seconds
