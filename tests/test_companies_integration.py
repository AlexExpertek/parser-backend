from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db.enums import LogLevel, RunStatus
from app.db.models import Company, Contact, CrawlRun, RunCompany, RunLog
from app.repositories.companies import CompanyRepository
from app.repositories.runs import RunRepository
from app.services.checko import (
    CheckoClient,
    CheckoConfigError,
    CheckoQuotaError,
    CheckoSearchPage,
    merge_origin,
    normalize_website,
    parse_checko_company_details,
    parse_checko_search_record,
    website_domain,
)
from app.services.company_search_service import CompanySearchService

pytestmark = pytest.mark.integration


class FakeChecko:
    def __init__(self, records: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.records = records or {}
        self.calls: list[tuple[str, str | None, bool]] = []
        self.closed = False

    async def search_by_okved(
        self,
        okved_code: str,
        *,
        region: str | None = None,
        active_only: bool = True,
        page: int = 1,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self.calls.append((okved_code, region, active_only))
        return list(self.records.get(okved_code, []))

    async def close(self) -> None:
        self.closed = True


def _record(inn: str, name: str, *, okved: str = "23.20") -> dict[str, Any]:
    return {
        "ОГРН": f"10277{inn[-6:]}",
        "ИНН": inn,
        "КПП": "770001001",
        "НаимСокр": name,
        "НаимПолн": f"Общество с ограниченной ответственностью {name}",
        "Статус": "Действующее",
        "РегионКод": "77",
        "ЮрАдрес": "Москва",
        "ОКВЭД": okved,
    }


async def test_company_search_service_upserts_and_deduplicates(
    test_db: Any,
    fake_redis: Any,
) -> None:
    records = {
        "23.20": [_record("7700000001", "ООО Огнеупор")],
        "23.20.10": [
            _record("7700000001", "ООО Огнеупор"),
            _record("7700000002", "ООО Кирпич", okved="23.20.10"),
        ],
    }
    fake_checko = FakeChecko(records)

    async with test_db.session_factory() as session:
        run = await RunRepository(session).create(
            trigger="manual",
            params={
                "providers": ["checko"],
                "okved_codes": ["23.20", "23.20.10"],
                "regions": ["77"],
                "active_only": True,
            },
            kind="company_search",
        )
        run_id = run.id

    service = CompanySearchService(
        run_id=run_id,
        session_factory=test_db.session_factory,
        redis=fake_redis,
        settings=test_db.settings,
        checko_factory=lambda settings, redis: fake_checko,
    )
    await service.run()

    assert fake_checko.closed is True
    assert fake_checko.calls == [
        ("23.20", "77", True),
        ("23.20.10", "77", True),
    ]

    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.kind == "company_search"
        assert run.status == RunStatus.COMPLETED.value
        assert run.pages_processed == 2
        assert run.items_found == 2
        assert run.errors_count == 0

        companies = list((await session.scalars(select(Company))).all())
        links = list((await session.scalars(select(RunCompany))).all())
        logs = list((await session.scalars(select(RunLog).where(RunLog.run_id == run_id))).all())

    assert len(companies) == 2
    assert len(links) == 2
    assert any(log.message == "Поиск компаний завершён" for log in logs)
    assert all(log.level != LogLevel.ERROR.value for log in logs)
    first = next(company for company in companies if company.inn == "7700000001")
    assert first.name == "ООО Огнеупор"
    assert first.okved_main == "23.20"
    assert set(first.okved_codes) == {"23.20", "23.20.10"}
    assert first.origins == [
        {
            "provider": "checko",
            "external_id": "7700000001",
            "url": "https://checko.ru/company/7700000001",
        }
    ]
    second = next(company for company in companies if company.inn == "7700000002")
    assert second.okved_main == "23.20.10"
    assert second.region_code == "77"
    assert second.address == "Москва"

    assert fake_redis.published
    assert any(
        "Поиск компаний завершён" in message
        for message in (message for _, message in fake_redis.published)
    )


async def test_company_search_service_marks_run_failed(
    test_db: Any,
    fake_redis: Any,
) -> None:
    class FailingChecko(FakeChecko):
        async def search_by_okved(
            self,
            okved_code: str,
            *,
            region: str | None = None,
            active_only: bool = True,
            page: int = 1,
            limit: int = 100,
        ) -> list[dict[str, Any]]:
            raise RuntimeError("Checko API недоступен")

    async with test_db.session_factory() as session:
        run_id = (
            await RunRepository(session).create(
                params={"providers": ["checko"], "okved_codes": ["23.20"]},
                kind="company_search",
            )
        ).id

    service = CompanySearchService(
        run_id=run_id,
        session_factory=test_db.session_factory,
        redis=fake_redis,
        settings=test_db.settings,
        checko_factory=lambda settings, redis: FailingChecko(),
    )
    await service.run()

    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.FAILED.value
        assert run.error_message is not None
        assert "Checko API недоступен" in run.error_message


async def test_checko_client_parses_and_respects_quota(
    test_db: Any,
    fake_redis: Any,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "data": {
                    "СтрВсего": 1,
                    "СтрТекущ": 1,
                    "Записи": [_record("7700000001", "ООО Огнеупор")],
                },
                "meta": {"status": "ok", "today_request_count": 1, "balance": 100.0},
            },
        )

    settings = test_db.settings.model_copy(update={"checko_daily_limit": 1})
    client = CheckoClient(settings, fake_redis)
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://api.checko.ru/v2",
    )
    try:
        records = await client.search_by_okved(
            "23.20", region="77", active_only=True
        )
        assert len(records) == 1
        assert records[0]["ИНН"] == "7700000001"
        assert len(requests) == 1
        url = requests[0].url
        assert url.params["key"] == "test-checko-key"
        assert url.params["by"] == "okved"
        assert url.params["obj"] == "org"
        assert url.params["query"] == "23.20"
        assert url.params["codes"] == "all"
        assert url.params["active"] == "true"
        assert url.params["region"] == "77"
        assert sum(fake_redis.counters.values()) == 1

        with pytest.raises(CheckoQuotaError):
            await client.search_by_okved("23.20")
        assert len(requests) == 1
    finally:
        await client.close()

    no_key_settings = test_db.settings.model_copy(update={"checko_api_key": None})
    no_key_client = CheckoClient(no_key_settings, fake_redis)
    try:
        with pytest.raises(CheckoConfigError):
            await no_key_client.search_by_okved("23.20")
    finally:
        await no_key_client.close()


def test_checko_parsers_and_merge_origin() -> None:
    parsed = parse_checko_search_record(
        _record("7700000001", "ООО Огнеупор", okved="23.20.10")
    )
    assert parsed is not None
    assert parsed["inn"] == "7700000001"
    assert parsed["name"] == "ООО Огнеупор"
    assert parsed["okved_main"] == "23.20.10"
    assert parsed["origin"]["provider"] == "checko"

    details = parse_checko_company_details(
        {
            "ИНН": "7700000001",
            "ОГРН": "1027700000001",
            "НаимСокр": "ООО Огнеупор",
            "НаимПолн": "ООО «Огнеупор»",
            "Статус": {"Код": "001", "Наим": "Действующее"},
            "ОКВЭД": {"Код": "23.20", "Наим": "Производство огнеупорных изделий"},
            "ОКВЭДДоп": [{"Код": "23.20.10"}],
            "Регион": {"Код": "77", "Наим": "Москва"},
            "ЮрАдрес": {"НасПункт": "Москва", "АдресРФ": "г. Москва, ул. Тестовая, 1"},
            "Контакты": {
                "Тел": ["+7 (495) 123-45-67"],
                "Емэйл": ["info@refractory.example"],
                "ВебСайт": "refractory.example",
            },
        }
    )
    assert details["name"] == "ООО Огнеупор"
    assert details["status"] == "Действующее"
    assert details["okved_codes"] == ["23.20", "23.20.10"]
    assert details["region"] == "Москва"
    assert details["city"] == "Москва"
    assert details["website"] == "https://refractory.example"
    assert details["website_domain"] == "refractory.example"
    assert details["emails"] == ["info@refractory.example"]
    assert details["phones"] == ["+7 (495) 123-45-67"]

    assert normalize_website("www.example.ru") == "https://www.example.ru"
    assert website_domain("https://www.example.ru/catalog/") == "example.ru"

    origin = {"provider": "checko", "external_id": "1", "url": "https://checko.ru/company/1"}
    merged = merge_origin([origin], dict(origin))
    assert merged == [origin]
    merged = merge_origin(merged, {"provider": "productcenter", "external_id": "2"})
    assert len(merged) == 2
    assert merged[1] == {"provider": "productcenter", "external_id": "2"}


async def test_checko_client_missing_key_unit(fake_redis: Any) -> None:
    from app.core.config import Settings

    settings = Settings(_env_file=None, checko_api_key=None)
    client = CheckoClient(settings, fake_redis)
    try:
        with pytest.raises(CheckoConfigError):
            await client.search_by_okved("23.20")
    finally:
        await client.close()


async def test_company_repository_find_by_name_is_cyrillic_case_insensitive(
    test_db: Any,
) -> None:
    async with test_db.session_factory() as session:
        company = Company(
            name="ООО Огнеупор",
            emails=[],
            phones=[],
            origins=[],
        )
        session.add(company)
        await session.commit()
        company_id = company.id

    async with test_db.session_factory() as session:
        repo = CompanyRepository(session)
        lower = await repo.find_by_name("ооо огнеупор")
        upper = await repo.find_by_name("ООО ОГНЕУПОР")
        trimmed = await repo.find_by_name("  ооо огнеупор  ")

    assert lower is not None and lower.id == company_id
    assert upper is not None and upper.id == company_id
    assert trimmed is not None and trimmed.id == company_id


class FakePagedChecko(FakeChecko):
    def __init__(self) -> None:
        super().__init__()
        self.page_calls: list[tuple[str, str | None, int]] = []

    async def search_by_okved_page(
        self,
        okved_code: str,
        *,
        region: str | None = None,
        active_only: bool = True,
        page: int = 1,
        limit: int = 100,
    ) -> CheckoSearchPage:
        self.page_calls.append((okved_code, region, page))
        if page == 1:
            return CheckoSearchPage(
                records=[_record("7700000101", "ООО Альфа")],
                page=1,
                total_pages=2,
            )
        if page == 2:
            return CheckoSearchPage(
                records=[_record("7700000102", "ООО Бета")],
                page=2,
                total_pages=2,
            )
        return CheckoSearchPage(records=[], page=page, total_pages=2)


async def test_checko_provider_paginates_all_pages(
    test_db: Any,
    fake_redis: Any,
) -> None:
    fake_checko = FakePagedChecko()
    async with test_db.session_factory() as session:
        run_id = (
            await RunRepository(session).create(
                params={
                    "providers": ["checko"],
                    "okved_codes": ["23.20"],
                    "keywords": [],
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
        checko_factory=lambda settings, redis: fake_checko,
    )
    await service.run()

    assert fake_checko.page_calls == [
        ("23.20", None, 1),
        ("23.20", None, 2),
    ]
    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.COMPLETED.value
        assert run.pages_processed == 2
        assert run.items_found == 2
        companies = list((await session.scalars(select(Company))).all())
        logs = list(
            (await session.scalars(select(RunLog).where(RunLog.run_id == run_id))).all()
        )
    assert {company.inn for company in companies} == {"7700000101", "7700000102"}
    assert any("стр. 2/2" in log.message for log in logs)


async def test_checko_client_returns_page_metadata(
    test_db: Any,
    fake_redis: Any,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page = int(request.url.params["page"])
        inn = "7700000201" if page == 1 else "7700000202"
        return httpx.Response(
            200,
            json={
                "data": {
                    "СтрВсего": 2,
                    "СтрТекущ": page,
                    "Записи": [_record(inn, f"ООО Страница {page}")],
                },
                "meta": {"status": "ok"},
            },
        )

    settings = test_db.settings.model_copy(update={"checko_daily_limit": 5})
    client = CheckoClient(settings, fake_redis)
    await client._client.aclose()
    client._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://api.checko.ru/v2",
    )
    try:
        first = await client.search_by_okved_page("23.20", page=1)
        second = await client.search_by_okved_page("23.20", page=2)
    finally:
        await client.close()

    assert first.page == 1
    assert first.total_pages == 2
    assert first.records[0]["ИНН"] == "7700000201"
    assert second.page == 2
    assert second.total_pages == 2
    assert second.records[0]["ИНН"] == "7700000202"
    assert [request.url.params["page"] for request in requests] == ["1", "2"]


class FakeCheckoWithDetails(FakeChecko):
    def __init__(self) -> None:
        super().__init__({"23.20": [_record("7700000301", "ООО Альфа")]})
        self.details_calls: list[str | None] = []

    async def get_company(
        self, *, inn: str | None = None, ogrn: str | None = None
    ) -> dict[str, Any]:
        self.details_calls.append(inn)
        return {
            "ИНН": inn,
            "ОГРН": "1027700000001",
            "НаимСокр": "ООО Альфа",
            "НаимПолн": 'ООО "Альфа"',
            "Статус": {"Наим": "Действующее"},
            "ОКВЭД": {"Код": "23.20"},
            "Регион": {"Код": "77", "Наим": "Москва"},
            "ЮрАдрес": {"НасПункт": "Москва", "АдресРФ": "Москва"},
            "Контакты": {
                "ВебСайт": "alfa.example",
                "Емэйл": ["info@alfa.example"],
                "Тел": ["+7 (495) 111-22-33"],
            },
        }

    async def remaining_quota(self) -> int:
        return 10


async def test_checko_provider_enriches_contacts_within_limit(
    test_db: Any,
    fake_redis: Any,
) -> None:
    fake_checko = FakeCheckoWithDetails()
    settings = test_db.settings.model_copy(
        update={"checko_enrich_limit_per_run": 5, "checko_daily_limit": 10}
    )
    async with test_db.session_factory() as session:
        run_id = (
            await RunRepository(session).create(
                params={
                    "providers": ["checko"],
                    "okved_codes": ["23.20"],
                    "keywords": [],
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
        settings=settings,
        checko_factory=lambda settings, redis: fake_checko,
    )
    await service.run()

    assert fake_checko.details_calls == ["7700000301"]
    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.COMPLETED.value
        assert run.pages_processed == 2
        assert run.items_found == 1
        company = await session.scalar(select(Company))
        assert company is not None
        assert company.emails == ["info@alfa.example"]
        assert company.phones == ["+7 (495) 111-22-33"]
        contacts = list((await session.scalars(select(Contact))).all())
    assert {contact.source_type for contact in contacts} == {"checko"}
    assert {contact.run_id for contact in contacts} == {run_id}
    assert {contact.email for contact in contacts if contact.email} == {
        "info@alfa.example"
    }
    assert {contact.phone for contact in contacts if contact.phone} == {
        "+7 (495) 111-22-33"
    }
    assert len(contacts) == 2
