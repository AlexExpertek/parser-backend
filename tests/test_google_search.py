from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db.enums import RunStatus
from app.db.models import Company, CrawlRun, RunCompany, RunLog
from app.repositories.runs import RunRepository
from app.services import company_providers as company_providers_module
from app.services.company_providers import (
    GoogleProvider,
    ProviderSearchParams,
    ProviderStatus,
)
from app.services.company_search_service import CompanySearchService
from app.services.google_search import (
    GoogleConfigError,
    GoogleQuotaError,
    GoogleSearchClient,
    build_google_query,
    google_result_allowed,
    parse_google_site_card,
)

pytestmark = pytest.mark.integration


class FakeHttpClient:
    def __init__(self, routes: dict[str, str]) -> None:
        self.routes = routes
        self.urls: list[str] = []

    async def get(self, url: str) -> httpx.Response:
        self.urls.append(url)
        request = httpx.Request("GET", url)
        if url not in self.routes:
            return httpx.Response(404, text="not found", request=request)
        return httpx.Response(200, text=self.routes[url], request=request)


def test_google_query_and_host_filter() -> None:
    assert build_google_query(" огнеупор ") == "огнеупор производитель"
    assert google_result_allowed("refractory.example") is True
    assert google_result_allowed("www.plant.ru") is True
    assert google_result_allowed("vk.com") is False
    assert google_result_allowed("www.google.com") is False
    assert google_result_allowed("sub.yandex.ru") is False
    assert google_result_allowed("") is False
    assert google_result_allowed(None) is False


async def test_google_client_parses_and_respects_quota(
    test_db: Any, fake_redis: Any
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "title": "Завод",
                        "link": "https://zavod.example/about",
                        "snippet": "Производитель",
                    }
                ]
            },
        )

    settings = test_db.settings.model_copy(
        update={
            "google_api_key": "test-google-key",
            "google_cse_cx": "test-cx",
            "google_daily_limit": 1,
        }
    )
    client = GoogleSearchClient(settings, fake_redis)
    await client._client.aclose()
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        items = await client.search("огнеупор производитель")
        assert len(items) == 1
        assert items[0]["link"] == "https://zavod.example/about"
        assert len(requests) == 1
        url = requests[0].url
        assert url.path == "/customsearch/v1"
        assert url.params["key"] == "test-google-key"
        assert url.params["cx"] == "test-cx"
        assert url.params["q"] == "огнеупор производитель"
        assert url.params["num"] == "10"
        assert url.params["hl"] == "ru"
        assert url.params["gl"] == "ru"
        assert url.params["lr"] == "lang_ru"
        assert sum(fake_redis.counters.values()) == 1

        with pytest.raises(GoogleQuotaError):
            await client.search("огнеупор производитель")
        assert len(requests) == 1
    finally:
        await client.close()

    no_key_settings = test_db.settings.model_copy(
        update={"google_api_key": None, "google_cse_cx": "test-cx"}
    )
    no_key_client = GoogleSearchClient(no_key_settings, fake_redis)
    try:
        with pytest.raises(GoogleConfigError):
            await no_key_client.search("огнеупор")
    finally:
        await no_key_client.close()


async def test_parse_google_site_card() -> None:
    url = "https://zavod.example/about"
    html = """<html><head>
      <meta property="og:site_name" content="АО «Завод»">
      <title>О заводе</title>
    </head><body>
      <h1>О компании</h1>
      <p>ИНН: 7700000001</p>
      <p>ОГРН 1027700000001</p>
      <p>Телефон: +7 (495) 123-45-67</p>
      <a href="mailto:info@zavod.example">info@zavod.example</a>
    </body></html>"""
    client = FakeHttpClient({url: html})

    company = await parse_google_site_card(
        client,  # type: ignore[arg-type]
        {"title": "Завод", "link": url},
    )

    assert company is not None
    assert company["name"] == "АО «Завод»"
    assert company["inn"] == "7700000001"
    assert company["ogrn"] == "1027700000001"
    assert company["website"] == "https://zavod.example"
    assert company["website_domain"] == "zavod.example"
    assert company["emails"] == ["info@zavod.example"]
    assert company["phones"]
    assert company["origin"] == {
        "provider": "google",
        "external_id": "zavod.example",
        "url": url,
    }

    assert (
        await parse_google_site_card(
            client,  # type: ignore[arg-type]
            {"title": "Соцсеть", "link": "https://vk.com/company"},
        )
        is None
    )
    assert (
        await parse_google_site_card(
            client,  # type: ignore[arg-type]
            {"title": "Нет страницы", "link": "https://missing.example/"},
        )
        is None
    )


class FakeGoogle:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.closed = False

    async def search(self, query: str) -> list[dict[str, Any]]:
        self.queries.append(query)
        return [
            {"title": "Завод", "link": "https://zavod.example/about"},
            {"title": "Дубль", "link": "https://zavod.example/contacts"},
            {"title": "Соцсеть", "link": "https://vk.com/zavod"},
            {"title": "Нет страницы", "link": "https://missing.example/"},
        ]

    async def close(self) -> None:
        self.closed = True


async def test_company_search_service_google_provider(
    test_db: Any,
    fake_redis: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed_links: list[str] = []

    async def fake_parse_google_site_card(
        client: Any, result: dict[str, Any]
    ) -> dict[str, Any] | None:
        link = str(result["link"])
        parsed_links.append(link)
        if "missing.example" in link:
            return None
        return {
            "inn": "7700000001",
            "ogrn": "1027700000001",
            "name": "АО Завод",
            "full_name": "АО Завод",
            "status": None,
            "okved_main": None,
            "okved_codes": [],
            "region": None,
            "region_code": None,
            "city": None,
            "address": None,
            "website": "https://zavod.example",
            "website_domain": "zavod.example",
            "emails": ["info@zavod.example"],
            "phones": [],
            "origin": {
                "provider": "google",
                "external_id": "zavod.example",
                "url": link,
            },
        }

    monkeypatch.setattr(
        company_providers_module, "parse_google_site_card", fake_parse_google_site_card
    )
    fake_google = FakeGoogle()

    async with test_db.session_factory() as session:
        run_id = (
            await RunRepository(session).create(
                params={
                    "providers": ["google"],
                    "okved_codes": [],
                    "keywords": ["огнеупор"],
                    "regions": [],
                    "active_only": True,
                },
                kind="company_search",
            )
        ).id

    service = CompanySearchService(
        run_id=run_id,
        session_factory=test_db.session_factory,
        redis=fake_redis,
        settings=test_db.settings,
        google_factory=lambda settings, redis: fake_google,
    )
    await service.run()

    assert fake_google.closed is True
    assert fake_google.queries == ["огнеупор производитель"]
    assert parsed_links == [
        "https://zavod.example/about",
        "https://missing.example/",
    ]

    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.COMPLETED.value
        assert run.pages_processed == 1
        assert run.items_found == 1
        assert run.errors_count == 0
        companies = list((await session.scalars(select(Company))).all())
        links = list((await session.scalars(select(RunCompany))).all())
        logs = list((await session.scalars(select(RunLog).where(RunLog.run_id == run_id))).all())

    assert len(companies) == 1
    company = companies[0]
    assert company.inn == "7700000001"
    assert company.website_domain == "zavod.example"
    assert company.origins == [
        {
            "provider": "google",
            "external_id": "zavod.example",
            "url": "https://zavod.example/about",
        }
    ]
    assert len(links) == 1
    assert any("Провайдер: Google" in log.message for log in logs)


class RecordingProviderContext:
    def __init__(self) -> None:
        self.saved_records: list[dict[str, Any]] = []
        self.logs: list[tuple[Any, str]] = []
        self.pages = 0
        self.companies = 0

    async def log(self, level: Any, message: str) -> None:
        self.logs.append((level, message))

    async def save_companies(
        self,
        records: list[dict[str, Any]],
        provider: str,
        matched_okved: str | None,
    ) -> tuple[int, int]:
        self.saved_records.extend(records)
        return len(records), 0

    async def add_stats(
        self, *, pages: int = 0, items: int = 0, errors: int = 0
    ) -> None:
        return None

    async def publish_progress(self, provider: str) -> None:
        return None

    async def is_cancelled(self) -> bool:
        return False

    def register_pages(self, count: int = 1) -> None:
        self.pages += count

    def register_companies(self, count: int) -> None:
        self.companies += count


async def test_google_provider_retries_failed_domain_and_skips_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SequenceGoogle:
        def __init__(self) -> None:
            self.queries: list[str] = []

        async def search(self, query: str) -> list[dict[str, Any]]:
            self.queries.append(query)
            if "фасад" in query:
                return [
                    {"link": "https://a.example/one"},
                    {"link": "https://b.example/"},
                    {"link": "https://a.example/two"},
                ]
            return [
                {"link": "https://a.example/ok"},
                {"link": "https://b.example/dup"},
                {"link": "https://c.example/"},
            ]

    parsed_links: list[str] = []

    async def fake_parse_google_site_card(
        client: Any, result: dict[str, Any]
    ) -> dict[str, Any] | None:
        link = str(result["link"])
        parsed_links.append(link)
        if link == "https://a.example/one":
            return None
        domain = link.split("//", 1)[1].split("/", 1)[0]
        return {
            "name": domain,
            "website": f"https://{domain}",
            "website_domain": domain,
            "emails": [],
            "phones": [],
            "origin": {
                "provider": "google",
                "external_id": domain,
                "url": link,
            },
        }

    monkeypatch.setattr(
        company_providers_module, "parse_google_site_card", fake_parse_google_site_card
    )
    ctx = RecordingProviderContext()
    google = SequenceGoogle()

    status = await GoogleProvider().search(
        ctx,  # type: ignore[arg-type]
        ProviderSearchParams(
            okved_codes=[],
            regions=[],
            active_only=True,
            keywords=["фасад", "кровля"],
        ),
        checko=None,  # type: ignore[arg-type]
        google=google,  # type: ignore[arg-type]
    )

    assert status is ProviderStatus.COMPLETED
    assert google.queries == ["фасад производитель", "кровля производитель"]
    assert parsed_links == [
        "https://a.example/one",
        "https://b.example/",
        "https://a.example/ok",
        "https://c.example/",
    ]
    assert [record["website_domain"] for record in ctx.saved_records] == [
        "b.example",
        "a.example",
        "c.example",
    ]
    assert ctx.pages == 2
    assert ctx.companies == 3
