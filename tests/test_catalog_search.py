from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db.enums import RunStatus
from app.db.models import Company, Contact, CrawlRun, RunCompany
from app.repositories.runs import RunRepository
from app.services import company_providers as company_providers_module
from app.services.catalog_search import (
    PRODUCTCENTER_BASE,
    PROIZVODITEL_BASE,
    _keyword_patterns,
    normalize_keywords,
    search_productcenter,
    search_proizvoditel_rf,
)
from app.services.company_search_service import CompanySearchService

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

    async def __aenter__(self) -> "FakeHttpClient":
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


def test_keywords_and_slug_patterns() -> None:
    assert normalize_keywords([" огнеупор ", "ОГНЕУПОР", "шамот", ""]) == [
        "огнеупор",
        "шамот",
    ]
    assert normalize_keywords([]) == []

    patterns = _keyword_patterns(["огнеупор"])
    assert len(patterns) == 1
    assert patterns[0].search("sukholozhskii-ognieupornyi-zavod")
    assert patterns[0].search("borovichskiy-kombinat-ogneuporov")
    assert patterns[0].search("semilukskiy-ogneupornyy-zavod")
    assert not patterns[0].search("polerkap-npk-antey")


async def test_productcenter_sitemap_and_card_parser() -> None:
    sitemap = (
        "<urlset>"
        "<url><loc>https://productcenter.ru/producers/7332/"
        "sukholozhskii-ognieupornyi-zavod</loc></url>"
        "<url><loc>https://productcenter.ru/producers/1/other-company</loc></url>"
        "</urlset>"
    )
    card_url = (
        "https://productcenter.ru/producers/7332/sukholozhskii-ognieupornyi-zavod"
    )
    card = """<html><head>
      <title>«Сухоложский огнеупорный завод», г.Сухой Лог. Каталог</title>
    </head><body>
      <h1>«Сухоложский огнеупорный завод»</h1>
      <p>ИНН 6633000665</p>
      <p>ОГРН 1026601871207</p>
      <p>сайт slsoz.ru</p>
      <p>Телефон (34373) 6-44-45, 6-44-00</p>
      <a href="mailto:mtk-sl@slsoz.ru?cc=info@productcenter.ru">mtk-sl@slsoz.ru</a>
    </body></html>"""
    client = FakeHttpClient(
        {
            f"{PRODUCTCENTER_BASE}/sitemaps/sitemap-producers.xml.gz": sitemap,
            card_url: card,
        }
    )

    companies = await search_productcenter(client, ["огнеупор"])

    assert len(companies) == 1
    company = companies[0]
    assert company["name"] == "«Сухоложский огнеупорный завод»"
    assert company["inn"] == "6633000665"
    assert company["ogrn"] == "1026601871207"
    assert company["website"] == "https://slsoz.ru"
    assert company["website_domain"] == "slsoz.ru"
    assert company["emails"] == ["mtk-sl@slsoz.ru"]
    assert company["phones"]
    assert company["city"] == "Сухой Лог"
    assert company["origin"] == {
        "provider": "productcenter",
        "external_id": "7332",
        "url": card_url,
    }
    assert len(client.urls) == 2


async def test_proizvoditel_sitemap_and_card_parser() -> None:
    index_url = f"{PROIZVODITEL_BASE}/sitemap.xml"
    page_url = f"{PROIZVODITEL_BASE}/sitemap.xml?page=1"
    card_url = f"{PROIZVODITEL_BASE}/producer/borovichskiy-kombinat-ogneuporov"
    index = (
        f"<sitemapindex><sitemap><loc>{page_url}</loc></sitemap></sitemapindex>"
    )
    page = (
        "<urlset>"
        f"<url><loc>{card_url}</loc></url>"
        f"<url><loc>{PROIZVODITEL_BASE}/article/ogneupornye-materialy</loc></url>"
        f"<url><loc>{PROIZVODITEL_BASE}/producer/polerkap-npk-antey</loc></url>"
        "</urlset>"
    )
    card = """<html><head>
      <title>Боровичский комбинат огнеупоров, Боровичи: огнеупоры. Отзывы, сайт</title>
    </head><body>
      <h1>Боровичский комбинат огнеупоров</h1>
      <p>ИНН: 5320000000</p>
      <p>ОГРН: 1025300000000</p>
      <p>Телефон: +7 (816) 645-00-00</p>
      <a href="https://www.bko.ru">www.bko.ru</a>
      <a href="mailto:info@bko.ru">info@bko.ru</a>
    </body></html>"""
    client = FakeHttpClient(
        {
            index_url: index,
            page_url: page,
            card_url: card,
        }
    )

    companies = await search_proizvoditel_rf(client, ["огнеупор"])

    assert len(companies) == 1
    company = companies[0]
    assert company["name"] == "Боровичский комбинат огнеупоров"
    assert company["inn"] == "5320000000"
    assert company["ogrn"] == "1025300000000"
    assert company["website"] == "https://www.bko.ru"
    assert company["website_domain"] == "bko.ru"
    assert company["emails"] == ["info@bko.ru"]
    assert company["phones"]
    assert company["city"] == "Боровичи"
    assert company["origin"] == {
        "provider": "proizvoditel_rf",
        "external_id": "borovichskiy-kombinat-ogneuporov",
        "url": card_url,
    }


class FakeChecko:
    async def search_by_okved(
        self,
        okved_code: str,
        *,
        region: str | None = None,
        active_only: bool = True,
        page: int = 1,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        return [
            {
                "ИНН": "7700000001",
                "ОГРН": "1027700000001",
                "НаимСокр": "ООО Огнеупор",
                "НаимПолн": "ООО «Огнеупор»",
                "Статус": "Действующее",
                "РегионКод": "77",
                "ОКВЭД": okved_code,
            }
        ]

    async def close(self) -> None:
        pass


async def test_company_search_combines_all_three_providers_and_dedupes(
    test_db: Any,
    fake_redis: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, list[str]]] = []

    async def fake_productcenter(client: Any, keywords: list[str]) -> list[dict[str, Any]]:
        calls.append(("productcenter", list(keywords)))
        return [
            {
                "inn": "7700000001",
                "ogrn": "1027700000001",
                "name": "ООО Огнеупор",
                "full_name": "ООО «Огнеупор»",
                "status": None,
                "okved_main": None,
                "okved_codes": [],
                "region": "Москва",
                "region_code": None,
                "city": "Москва",
                "address": None,
                "website": "https://refractory.example",
                "website_domain": "refractory.example",
                "emails": ["info@refractory.example"],
                "phones": ["+7 (495) 123-45-67"],
                "origin": {
                    "provider": "productcenter",
                    "external_id": "7332",
                    "url": "https://productcenter.ru/producers/7332/test",
                },
            }
        ]

    async def fake_proizvoditel(client: Any, keywords: list[str]) -> list[dict[str, Any]]:
        calls.append(("proizvoditel_rf", list(keywords)))
        return [
            {
                "inn": "7700000002",
                "ogrn": "1027700000002",
                "name": "ООО Второй завод",
                "full_name": "ООО «Второй завод»",
                "status": None,
                "okved_main": None,
                "okved_codes": [],
                "region": None,
                "region_code": None,
                "city": "Боровичи",
                "address": None,
                "website": "https://second.example",
                "website_domain": "second.example",
                "emails": [],
                "phones": [],
                "origin": {
                    "provider": "proizvoditel_rf",
                    "external_id": "second-zavod",
                    "url": "https://xn--b1aedfedwrdfl5a6k.xn--p1ai/producer/second-zavod",
                },
            }
        ]

    monkeypatch.setattr(
        company_providers_module, "search_productcenter", fake_productcenter
    )
    monkeypatch.setattr(
        company_providers_module, "search_proizvoditel_rf", fake_proizvoditel
    )

    async with test_db.session_factory() as session:
        run_id = (
            await RunRepository(session).create(
                params={
                    "providers": ["checko", "productcenter", "proizvoditel_rf"],
                    "okved_codes": ["23.20"],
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
        checko_factory=lambda settings, redis: FakeChecko(),
    )
    await service.run()

    assert calls == [
        ("productcenter", ["огнеупор"]),
        ("proizvoditel_rf", ["огнеупор"]),
    ]
    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.COMPLETED.value
        assert run.pages_processed == 3
        assert run.items_found == 2
        assert run.errors_count == 0
        companies = list((await session.scalars(select(Company))).all())
        links = list((await session.scalars(select(RunCompany))).all())
        contacts = list((await session.scalars(select(Contact))).all())

    assert len(companies) == 2
    assert len(links) == 2
    assert len(contacts) == 2
    assert all(contact.run_id == run_id for contact in contacts)
    assert all(contact.source_type == "catalog" for contact in contacts)
    assert all(contact.context_name == "ООО Огнеупор" for contact in contacts)
    assert all(contact.source_url == "https://refractory.example" for contact in contacts)
    email_contact = next(contact for contact in contacts if contact.email)
    assert email_contact.email == "info@refractory.example"
    assert email_contact.phone is None
    phone_contact = next(contact for contact in contacts if contact.phone)
    assert phone_contact.email is None
    assert phone_contact.phone == "+7 (495) 123-45-67"
    first_company = next(item for item in companies if item.inn == "7700000001")
    assert {contact.company_id for contact in contacts} == {first_company.id}
    merged = next(item for item in companies if item.inn == "7700000001")
    assert set(merged.okved_codes) == {"23.20"}
    assert {origin["provider"] for origin in merged.origins} == {
        "checko",
        "productcenter",
    }
    assert merged.website == "https://refractory.example"
    assert merged.emails == ["info@refractory.example"]
    assert merged.phones == ["+7 (495) 123-45-67"]
    assert merged.region == "Москва"
    assert merged.city == "Москва"
    second = next(item for item in companies if item.inn == "7700000002")
    assert second.origins[0]["provider"] == "proizvoditel_rf"
