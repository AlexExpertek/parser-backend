import asyncio
from typing import Any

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

    def load_cookies(self, cookies: list[dict[str, Any]]) -> None:
        for cookie in cookies:
            name = str(cookie.get("name") or "")
            value = cookie.get("value")
            if not name or value is None:
                continue
            domain = str(cookie.get("domain") or "")
            path = str(cookie.get("path") or "/")
            try:
                if domain:
                    self._client.cookies.set(name, str(value), domain=domain, path=path)
                else:
                    self._client.cookies.set(name, str(value), path=path)
            except Exception:
                continue

    def export_cookies(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for cookie in self._client.cookies.jar:
            result.append(
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path,
                    "secure": bool(cookie.secure),
                    "expires": cookie.expires,
                }
            )
        return result

    def clear_cookies(self) -> None:
        self._client.cookies.clear()

    async def close(self) -> None:
        await self._client.aclose()
