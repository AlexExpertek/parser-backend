import asyncio
from typing import Any

from playwright.async_api import async_playwright

from app.core.exceptions import FetchError, SourceAuthError
from app.parser.config import SourceAuthConfig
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
        self._contexts: dict[str, Any] = {}
        self._pending_states: dict[str, dict[str, Any] | None] = {}

    async def _ensure_browser(self) -> None:
        if self._browser is not None:
            return
        async with self._lock:
            if self._browser is not None:
                return
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=True)

    async def _new_isolated_context(self, storage_state: dict[str, Any] | None = None) -> Any:
        await self._ensure_browser()
        kwargs: dict[str, Any] = {
            "user_agent": self.user_agent,
            "locale": "ru-RU",
            "ignore_https_errors": True,
        }
        if storage_state:
            kwargs["storage_state"] = storage_state
        return await self._browser.new_context(**kwargs)

    async def configure_session(
        self, session_key: str, storage_state: dict[str, Any] | None
    ) -> None:
        async with self._lock:
            self._pending_states[session_key] = storage_state
            context = self._contexts.pop(session_key, None)
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass

    async def _get_context(self, session_key: str) -> Any:
        await self._ensure_browser()
        async with self._lock:
            existing = self._contexts.get(session_key)
            if existing is not None:
                return existing
            state = self._pending_states.pop(session_key, None)
            context = await self._new_context_no_lock(state)
            self._contexts[session_key] = context
            return context

    async def _new_context_no_lock(self, storage_state: dict[str, Any] | None) -> Any:
        kwargs: dict[str, Any] = {
            "user_agent": self.user_agent,
            "locale": "ru-RU",
            "ignore_https_errors": True,
        }
        if storage_state:
            kwargs["storage_state"] = storage_state
        return await self._browser.new_context(**kwargs)

    async def fetch(self, url: str, *, session_key: str = "default") -> FetchResult:
        async with self._semaphore:
            context = await self._get_context(session_key)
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
                await page.close()

    async def check_session(
        self,
        url: str,
        selector: str | None,
        storage_state: dict[str, Any] | None,
    ) -> bool:
        async with self._semaphore:
            context = await self._new_isolated_context(storage_state)
            page = await context.new_page()
            try:
                response = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                )
                if response is not None and response.status >= 400:
                    return False
                try:
                    await page.wait_for_load_state("networkidle", timeout=2500)
                except Exception:
                    pass
                if selector:
                    try:
                        await page.locator(selector).first.wait_for(state="visible", timeout=5000)
                    except Exception:
                        return False
                return True
            except Exception:
                return False
            finally:
                await context.close()

    async def login(
        self,
        auth: SourceAuthConfig,
        username: str,
        password: str,
    ) -> dict[str, Any]:
        async with self._semaphore:
            context = await self._new_isolated_context()
            page = await context.new_page()
            try:
                await page.goto(
                    auth.login_url,
                    wait_until="domcontentloaded",
                    timeout=self.timeout_ms,
                )
                try:
                    await page.wait_for_load_state("networkidle", timeout=3000)
                except Exception:
                    pass
                await page.fill(auth.username_selector, username)
                await page.fill(auth.password_selector, password)
                if auth.submit_selector:
                    await page.click(auth.submit_selector)
                else:
                    await page.press(auth.password_selector, "Enter")
                try:
                    await page.wait_for_load_state(
                        "networkidle", timeout=min(self.timeout_ms, 15000)
                    )
                except Exception:
                    pass
                await page.wait_for_timeout(500)

                if auth.success_selector:
                    try:
                        await page.locator(auth.success_selector).first.wait_for(
                            state="visible", timeout=5000
                        )
                    except Exception as exc:
                        raise SourceAuthError(
                            f"Login failed for {auth.login_url}: "
                            f"success selector {auth.success_selector!r} not found"
                        ) from exc
                if auth.success_url_contains and auth.success_url_contains not in page.url:
                    raise SourceAuthError(
                        f"Login failed for {auth.login_url}: "
                        f"URL does not contain {auth.success_url_contains!r}"
                    )
                state: dict[str, Any] = await context.storage_state()
                return state
            except SourceAuthError:
                raise
            except Exception as exc:
                raise SourceAuthError(f"Login failed for {auth.login_url}: {exc}") from exc
            finally:
                await context.close()

    async def export_storage_state(self, session_key: str) -> dict[str, Any] | None:
        context = self._contexts.get(session_key)
        if context is None:
            return None
        try:
            state: dict[str, Any] = await context.storage_state()
            return state
        except Exception:
            return None

    async def close_context(self, session_key: str) -> None:
        async with self._lock:
            self._pending_states.pop(session_key, None)
            context = self._contexts.pop(session_key, None)
        if context is not None:
            try:
                await context.close()
            except Exception:
                pass

    async def close(self) -> None:
        async with self._lock:
            contexts = list(self._contexts.values())
            self._contexts.clear()
            self._pending_states.clear()
        for context in contexts:
            try:
                await context.close()
            except Exception:
                pass
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
