import asyncio

import httpx

from app.core.exceptions import FetchError
from app.parser.fetch.base import DEFAULT_USER_AGENT
from app.parser.models import FetchResult

RETRY_STATUSES = {429, 500, 502, 503, 504}


class HttpFetcher:
    def __init__(
        self,
        timeout: float = 20.0,
        retries: int = 2,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.retries = max(0, retries)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers={
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.6",
            },
        )

    async def fetch(self, url: str) -> FetchResult:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                response = await self._client.get(url)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt < self.retries:
                    await asyncio.sleep(0.8 * (2**attempt))
                    continue
                break

            if response.status_code in RETRY_STATUSES and attempt < self.retries:
                await asyncio.sleep(0.8 * (2**attempt))
                continue

            return FetchResult(
                url=url,
                final_url=str(response.url),
                status_code=response.status_code,
                html=response.text,
                mode="http",
            )

        raise FetchError(f"Failed to fetch {url}: {last_error or 'retry status'}")

    async def close(self) -> None:
        await self._client.aclose()
