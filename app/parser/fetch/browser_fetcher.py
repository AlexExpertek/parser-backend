import asyncio
from typing import Any

from playwright.async_api import async_playwright

from app.core.exceptions import FetchError
from app.parser.fetch.base import DEFAULT_USER_AGENT
from app.parser.models import FetchResult


class BrowserFetcher:
    def __init__(
        self,
        timeout_seconds: float = 30.0,
        concurrency: int = 1,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self.timeout_ms = int(timeout_seconds * 1000)
        self.user_agent = user_agent
        self._semaphore = asyncio.Semaphore(max(1, concurrency))
        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._browser: Any = None

    async def _ensure_browser(self) -> None:
        async with self._lock:
            if self._browser is not None:
                return
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=True)

    async def fetch(self, url: str) -> FetchResult:
        async with self._semaphore:
            await self._ensure_browser()
            context = await self._browser.new_context(
                user_agent=self.user_agent,
                locale="ru-RU",
                ignore_https_errors=True,
            )
            page = await context.new_page()
            try:
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                )
                try:
                    await page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                await page.wait_for_timeout(500)
                html = await page.content()
                final_url = page.url
                status = response.status if response is not None else 0
                return FetchResult(
                    url=url,
                    final_url=final_url,
                    status_code=status,
                    html=html,
                    mode="browser",
                )
            except Exception as exc:  # Playwright raises several error types
                raise FetchError(f"Playwright failed for {url}: {exc}") from exc
            finally:
                await context.close()

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
