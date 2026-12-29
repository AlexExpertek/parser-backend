import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_arq_pool, get_redis
from app.core.config import Settings, get_settings
from app.db.models import (
    Company,
    Contact,
    ContactIndustry,
    CrawlRun,
    Industry,
    Item,
    ItemIndustry,
    Mailing,
    Page,
    Source,
)
from app.db.session import get_session
from app.main import create_app
from app.services.bitrix24 import BitrixError
from app.services.checko import CheckoClient
from app.services.mailing_service import MailingService

pytestmark = pytest.mark.integration

API = "/api/v1"


@dataclass(slots=True)
class ApiEnv:
    client: httpx.AsyncClient
    db: Any
    redis: Any
    arq_pool: Any


async def run_mailing_jobs(env: ApiEnv) -> int:
    jobs = [job for job in env.arq_pool.jobs if job[0] == "run_mailing_job"]
    env.arq_pool.jobs[:] = [
        job for job in env.arq_pool.jobs if job[0] != "run_mailing_job"
    ]
    for function, args, _kwargs in jobs:
        assert function == "run_mailing_job"
        async with env.db.session_factory() as session:
            await MailingService(session, env.db.settings).deliver(args[0])
    return len(jobs)


@pytest_asyncio.fixture
async def api_env(
    test_db: Any,
    fake_redis: Any,
    fake_arq_pool: Any,
) -> AsyncIterator[ApiEnv]:
    app = create_app()
    app.state.redis = fake_redis
    app.state.arq_pool = fake_arq_pool

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        async with test_db.session_factory() as session:
            yield session

    def override_get_settings() -> Settings:
        return test_db.settings

    app.dependency_overrides[get_session] = override_get_session
    app.dependency_overrides[get_settings] = override_get_settings
    app.dependency_overrides[get_redis] = lambda: fake_redis
    app.dependency_overrides[get_arq_pool] = lambda: fake_arq_pool

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield ApiEnv(client=client, db=test_db, redis=fake_redis, arq_pool=fake_arq_pool)
    app.dependency_overrides.clear()


def source_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "key": "site_one",
        "name": "Тестовый сайт",
        "base_url": "https://example.ru/",
        "mode": "http",
        "max_pages": 10,
        "max_depth": 2,
        "delay_seconds": 0.5,
        "obey_robots": True,
        "include_patterns": ["https://example\\.ru/"],
        "exclude_patterns": ["/upload/"],
        "product_link_patterns": ["/product/"],
        "selectors": {"name": "h1"},
        "auth": {},
        "enabled": True,
    }
    payload.update(overrides)
    return payload


def valid_search_config() -> dict[str, Any]:
    return {
        "priority_phrases": [{"term": "тестовая лента", "weight": 10.0}],
        "material_terms": ["алюминий"],
        "product_terms": ["лента"],
        "material_product_weight": 4.0,
        "boost_terms": ["АД31"],
        "boost_weight": 1.0,
    }


async def auth_headers(env: ApiEnv) -> dict[str, str]:
    response = await env.client.post(
        f"{API}/auth/login",
        json={"username": "admin", "password": "admin"},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def test_login_and_protected_endpoints(api_env: ApiEnv) -> None:
    env = api_env
    for path in ("/sources", "/runs", "/search-settings", "/auth/me", "/companies"):
        response = await env.client.get(f"{API}{path}")
        assert response.status_code == 401, path

    response = await env.client.get(
        f"{API}/sources", headers={"Authorization": "Bearer fake.token.value"}
    )
    assert response.status_code == 401

    wrong = await env.client.post(
        f"{API}/auth/login",
        json={"username": "admin", "password": "wrong"},
    )
    assert wrong.status_code == 401

    login = await env.client.post(
        f"{API}/auth/login",
        json={"username": "admin", "password": "admin"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    me = await env.client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"


async def test_sources_crud_validation_and_delete(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    created = await env.client.post(f"{API}/sources", headers=headers, json=source_payload())
    assert created.status_code == 201, created.text
    source = created.json()
    source_id = source["id"]
    assert source["key"] == "site_one"
    assert source["start_urls"] == ["https://example.ru/"]
    assert source["selectors"] == {"name": "h1"}

    duplicate = await env.client.post(f"{API}/sources", headers=headers, json=source_payload())
    assert duplicate.status_code == 409

    invalid = await env.client.post(
        f"{API}/sources",
        headers=headers,
        json=source_payload(key="bad key", mode="telepathy"),
    )
    assert invalid.status_code == 422

    listed = await env.client.get(f"{API}/sources", headers=headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [source_id]

    fetched = await env.client.get(f"{API}/sources/{source_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Тестовый сайт"

    updated_payload = source_payload(
        name="Обновлённый сайт",
        mode="browser",
        max_pages=25,
        enabled=False,
        start_urls=["https://example.ru/catalog/"],
    )
    updated = await env.client.put(
        f"{API}/sources/{source_id}", headers=headers, json=updated_payload
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["name"] == "Обновлённый сайт"
    assert body["mode"] == "browser"
    assert body["max_pages"] == 25
    assert body["enabled"] is False
    assert body["start_urls"] == ["https://example.ru/catalog/"]

    deleted = await env.client.delete(f"{API}/sources/{source_id}", headers=headers)
    assert deleted.status_code == 204
    assert (await env.client.get(f"{API}/sources/{source_id}", headers=headers)).status_code == 404
    assert (await env.client.get(f"{API}/sources", headers=headers)).json() == []


async def test_source_key_autogenerated_from_domain_and_name(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    first_payload = source_payload(base_url="https://www.realit.ru/catalog/", name="РЕАЛИТ")
    first_payload.pop("key")
    first = await env.client.post(f"{API}/sources", headers=headers, json=first_payload)
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["key"] == "realit"

    second_payload = source_payload(base_url="https://realit.ru/products/", name="РЕАЛИТ 2")
    second_payload.pop("key")
    second = await env.client.post(f"{API}/sources", headers=headers, json=second_payload)
    assert second.status_code == 201, second.text
    assert second.json()["key"] == "realit-2"

    fallback_payload = source_payload(base_url="http://127.0.0.1/", name="Стройка")
    fallback_payload.pop("key")
    fallback = await env.client.post(f"{API}/sources", headers=headers, json=fallback_payload)
    assert fallback.status_code == 201, fallback.text
    assert fallback.json()["key"] == "stroyka"

    update_payload = source_payload(
        base_url="https://www.realit.ru/catalog/",
        name="РЕАЛИТ обновлённый",
    )
    update_payload.pop("key")
    updated = await env.client.put(
        f"{API}/sources/{first_body['id']}", headers=headers, json=update_payload
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["key"] == "realit"


async def test_source_with_history_cannot_be_deleted(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)
    created = await env.client.post(f"{API}/sources", headers=headers, json=source_payload())
    source_id = created.json()["id"]

    async with env.db.session_factory() as session:
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add(run)
        await session.flush()
        session.add(
            Page(
                run_id=run.id,
                source_id=source_id,
                url="https://example.ru/catalog/",
                final_url="https://example.ru/catalog/",
                status_code=200,
                fetch_mode="http",
                depth=0,
                is_relevant=False,
            )
        )
        await session.commit()

    deleted = await env.client.delete(f"{API}/sources/{source_id}", headers=headers)
    assert deleted.status_code == 409
    assert "страницы" in deleted.json()["detail"]
    assert (await env.client.get(f"{API}/sources/{source_id}", headers=headers)).status_code == 200


async def test_search_settings_versions_history_restore_and_preview(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    initial = await env.client.get(f"{API}/search-settings", headers=headers)
    assert initial.status_code == 200
    initial_body = initial.json()
    assert initial_body["version"] == 1
    assert initial_body["is_active"] is True

    preview = await env.client.post(
        f"{API}/search-settings/preview",
        headers=headers,
        json={
            "name": "Алюминиевая лента АД31",
            "description": "алюминиевая лента в рулонах",
            "characteristics": {},
        },
    )
    assert preview.status_code == 200
    assert preview.json()["matched"] is True
    assert preview.json()["score"] > 0

    empty_save = await env.client.put(
        f"{API}/search-settings",
        headers=headers,
        json={
            "config": {
                "priority_phrases": [],
                "material_terms": [],
                "product_terms": [],
                "terms": [],
            },
            "comment": "Пусто",
        },
    )
    assert empty_save.status_code == 422

    saved = await env.client.put(
        f"{API}/search-settings",
        headers=headers,
        json={"config": valid_search_config(), "comment": "Тестовая версия"},
    )
    assert saved.status_code == 200, saved.text
    saved_body = saved.json()
    assert saved_body["version"] == 2
    assert saved_body["is_active"] is True
    assert saved_body["comment"] == "Тестовая версия"
    assert saved_body["config"]["priority_phrases"][0]["term"] == "тестовая лента"

    active = await env.client.get(f"{API}/search-settings", headers=headers)
    assert active.json()["version"] == 2

    history = await env.client.get(f"{API}/search-settings/history", headers=headers)
    assert history.status_code == 200
    history_body = history.json()
    assert history_body["total"] == 2
    assert [(item["version"], item["is_active"]) for item in history_body["items"]] == [
        (2, True),
        (1, False),
    ]

    restored = await env.client.post(f"{API}/search-settings/1/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    restored_body = restored.json()
    assert restored_body["version"] == 3
    assert restored_body["is_active"] is True
    assert restored_body["comment"] == "Восстановлена версия 1"
    assert restored_body["config"]["priority_phrases"] == initial_body["config"]["priority_phrases"]

    missing = await env.client.post(f"{API}/search-settings/999/restore", headers=headers)
    assert missing.status_code == 404


async def test_runs_create_list_get_and_cancel(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    created = await env.client.post(f"{API}/runs", headers=headers, json={})
    assert created.status_code == 201, created.text
    run = created.json()
    run_id = run["id"]
    assert run["status"] == "queued"
    assert run["params"]["search_source"] == "global"
    assert run["params"]["search_settings_version"] == 1
    assert run["params"]["search_config"]["priority_phrases"]
    assert len(env.arq_pool.jobs) == 1
    function, args, kwargs = env.arq_pool.jobs[0]
    assert function == "run_parser_job"
    assert args == (run_id,)
    assert kwargs["_job_id"] == f"run-{run_id}"

    override = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={"source_keys": ["kumz"], "search_config": valid_search_config()},
    )
    assert override.status_code == 201, override.text
    override_body = override.json()
    assert override_body["params"]["source_keys"] == ["kumz"]
    assert override_body["params"]["search_source"] == "override"
    assert "search_settings_version" not in override_body["params"]
    assert override_body["params"]["search_config"]["priority_phrases"][0]["term"] == (
        "тестовая лента"
    )
    assert len(env.arq_pool.jobs) == 2

    listed = await env.client.get(f"{API}/runs", headers=headers)
    assert listed.status_code == 200
    list_body = listed.json()
    assert list_body["total"] == 2
    assert [item["id"] for item in list_body["items"]] == [override_body["id"], run_id]

    fetched = await env.client.get(f"{API}/runs/{run_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["id"] == run_id
    assert (
        await env.client.get(f"{API}/runs/999999", headers=headers)
    ).status_code == 404

    cancelled = await env.client.post(f"{API}/runs/{run_id}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["cancel_requested"] is True
    assert env.redis.values[f"run:{run_id}:cancel"] == "1"
    assert (
        await env.client.post(f"{API}/runs/999999/cancel", headers=headers)
    ).status_code == 404


async def test_company_search_run_is_enqueued(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    created = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["checko"],
                "okved_codes": ["23.20", "23.20.10"],
                "regions": ["77"],
            },
        },
    )
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["kind"] == "company_search"
    assert run["params"] == {
        "providers": ["checko"],
        "okved_codes": ["23.20", "23.20.10"],
        "keywords": [],
        "regions": ["77"],
        "active_only": True,
    }

    assert len(env.arq_pool.jobs) == 1
    function, args, kwargs = env.arq_pool.jobs[0]
    assert function == "run_company_search_job"
    assert args == (run["id"],)
    assert kwargs["_job_id"] == f"run-{run['id']}"

    listed = await env.client.get(f"{API}/runs", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["items"][0]["kind"] == "company_search"

    missing_params = await env.client.post(
        f"{API}/runs", headers=headers, json={"kind": "company_search"}
    )
    assert missing_params.status_code == 422
    empty_okved = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={"kind": "company_search", "company_search": {"okved_codes": []}},
    )
    assert empty_okved.status_code == 422
    no_keywords = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["productcenter"],
                "okved_codes": [],
                "keywords": [],
            },
        },
    )
    assert no_keywords.status_code == 422
    google_no_keywords = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["google"],
                "okved_codes": [],
                "keywords": [],
            },
        },
    )
    assert google_no_keywords.status_code == 422
    google_run = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["google"],
                "okved_codes": [],
                "keywords": ["алюминий"],
            },
        },
    )
    assert google_run.status_code == 201, google_run.text
    assert google_run.json()["params"]["providers"] == ["google"]
    assert google_run.json()["params"]["keywords"] == ["алюминий"]
    assert google_run.json()["params"]["okved_codes"] == []
    catalog_run = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["productcenter", "proizvoditel_rf"],
                "okved_codes": [],
                "keywords": [" алюминиевая лента ", "теплоизоляция", ""],
            },
        },
    )
    assert catalog_run.status_code == 201, catalog_run.text
    assert catalog_run.json()["params"]["okved_codes"] == []
    assert catalog_run.json()["params"]["keywords"] == [
        "алюминиевая лента",
        "теплоизоляция",
    ]
    assert catalog_run.json()["params"]["regions"] == []
    bad_region = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "company_search",
            "company_search": {
                "providers": ["checko"],
                "okved_codes": ["23.20"],
                "regions": ["7"],
            },
        },
    )
    assert bad_region.status_code == 422


async def test_full_run_is_enqueued(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    created = await env.client.post(f"{API}/runs", headers=headers, json={"kind": "full"})
    assert created.status_code == 201, created.text
    run = created.json()
    assert run["kind"] == "full"
    params = run["params"]
    assert params["search_source"] == "global"
    assert params["search_settings_version"] == 1
    assert params["search_config"]["priority_phrases"]
    assert params["providers"] == [
        "checko",
        "productcenter",
        "proizvoditel_rf",
        "google",
    ]
    assert params["okved_codes"] == ["24.42", "23.99"]
    assert params["keywords"] == [
        "алюминий",
        "теплоизоляция",
        "утеплитель",
        "минеральная вата",
    ]
    assert params["regions"] == []
    assert params["active_only"] is True
    assert len(env.arq_pool.jobs) == 1
    function, args, kwargs = env.arq_pool.jobs[0]
    assert function == "run_full_job"
    assert args == (run["id"],)
    assert kwargs["_job_id"] == f"run-{run['id']}"

    custom = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "full",
            "source_keys": ["kumz"],
            "company_search": {
                "providers": ["productcenter"],
                "okved_codes": [],
                "keywords": ["алюминиевая лента"],
                "regions": ["77"],
            },
        },
    )
    assert custom.status_code == 201, custom.text
    custom_body = custom.json()
    assert custom_body["kind"] == "full"
    assert custom_body["params"]["source_keys"] == ["kumz"]
    assert custom_body["params"]["providers"] == ["productcenter"]
    assert custom_body["params"]["okved_codes"] == []
    assert custom_body["params"]["keywords"] == ["алюминиевая лента"]
    assert custom_body["params"]["regions"] == ["77"]
    assert custom_body["params"]["active_only"] is True
    assert len(env.arq_pool.jobs) == 2

    invalid_full = await env.client.post(
        f"{API}/runs",
        headers=headers,
        json={
            "kind": "full",
            "company_search": {"providers": ["checko"], "okved_codes": []},
        },
    )
    assert invalid_full.status_code == 422


async def test_companies_list_details_and_source_creation(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        with_site = Company(
            inn="7700000001",
            name="Огнеупорный завод",
            okved_main="23.20",
            okved_codes=["23.20", "23.20.10"],
            website="https://refractory.example/",
            website_domain="refractory.example",
            origins=[{"provider": "checko", "external_id": "7700000001"}],
            emails=[],
            phones=[],
        )
        without_site = Company(
            inn="7700000002",
            name="Завод без сайта",
            okved_main="23.20",
            okved_codes=["23.20"],
            origins=[{"provider": "checko", "external_id": "7700000002"}],
            emails=[],
            phones=[],
        )
        session.add_all([with_site, without_site])
        await session.commit()
        with_site_id = with_site.id
        without_site_id = without_site.id

    listed = await env.client.get(f"{API}/companies", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2

    with_site_only = await env.client.get(
        f"{API}/companies", headers=headers, params={"has_website": "true"}
    )
    assert with_site_only.status_code == 200
    assert with_site_only.json()["total"] == 1
    assert with_site_only.json()["items"][0]["inn"] == "7700000001"

    searched = await env.client.get(
        f"{API}/companies", headers=headers, params={"q": "огнеупорный"}
    )
    assert searched.status_code == 200
    assert searched.json()["total"] == 1

    detail = await env.client.get(f"{API}/companies/{with_site_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["okved_codes"] == ["23.20", "23.20.10"]

    source = await env.client.post(
        f"{API}/companies/{with_site_id}/source", headers=headers
    )
    assert source.status_code == 201, source.text
    source_body = source.json()
    assert source_body["key"] == "co-7700000001"
    assert source_body["base_url"] == "https://refractory.example/"
    assert source_body["start_urls"] == ["https://refractory.example/"]
    assert source_body["enabled"] is True

    detail_after = await env.client.get(f"{API}/companies/{with_site_id}", headers=headers)
    assert detail_after.json()["source_id"] == source_body["id"]

    again = await env.client.post(
        f"{API}/companies/{with_site_id}/source", headers=headers
    )
    assert again.status_code == 201
    assert again.json()["id"] == source_body["id"]

    missing_site = await env.client.post(
        f"{API}/companies/{without_site_id}/source", headers=headers
    )
    assert missing_site.status_code == 400
    assert "не указан сайт" in missing_site.json()["detail"].lower()


async def test_company_enrichment_from_checko(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        company = Company(
            inn="7700000003",
            name="ООО Контакты",
            origins=[
                {
                    "provider": "checko",
                    "external_id": "7700000003",
                    "url": "https://checko.ru/company/7700000003",
                }
            ],
            emails=[],
            phones=[],
        )
        session.add(company)
        await session.commit()
        company_id = company.id

    async def fake_get_company(
        self: CheckoClient, *, inn: str | None = None, ogrn: str | None = None
    ) -> dict[str, Any]:
        return {
            "ИНН": inn,
            "ОГРН": "1027700000003",
            "НаимСокр": "ООО Контакты",
            "НаимПолн": "Общество с ограниченной ответственностью «Контакты»",
            "Статус": {"Код": "001", "Наим": "Действующее"},
            "ОКВЭД": {"Код": "23.20"},
            "ОКВЭДДоп": [{"Код": "23.20.10"}],
            "Регион": {"Код": "77", "Наим": "Москва"},
            "ЮрАдрес": {"НасПункт": "Москва", "АдресРФ": "г. Москва, ул. Тестовая, 1"},
            "Контакты": {
                "Тел": ["+7 (495) 123-45-67"],
                "Емэйл": ["info@refractory.example"],
                "ВебСайт": "refractory.example",
            },
        }

    monkeypatch.setattr(CheckoClient, "get_company", fake_get_company)

    enriched = await env.client.post(
        f"{API}/companies/{company_id}/enrich", headers=headers
    )
    assert enriched.status_code == 200, enriched.text
    body = enriched.json()
    assert body["full_name"] == "Общество с ограниченной ответственностью «Контакты»"
    assert body["website"] == "https://refractory.example"
    assert body["website_domain"] == "refractory.example"
    assert body["emails"] == ["info@refractory.example"]
    assert body["phones"] == ["+7 (495) 123-45-67"]
    assert body["region"] == "Москва"
    assert body["okved_codes"] == ["23.20", "23.20.10"]
    assert len(body["origins"]) == 1


async def test_industries_tree_crud_item_linking_and_filtering(api_env: ApiEnv) -> None:
    env = api_env
    assert (await env.client.get(f"{API}/industries")).status_code == 401
    headers = await auth_headers(env)

    root = await env.client.post(
        f"{API}/industries",
        headers=headers,
        json={
            "name": "Строительство",
            "description": "Строительная отрасль",
            "keywords": ["фасад", "кровля", "фасад", "  "],
        },
    )
    assert root.status_code == 201, root.text
    root_body = root.json()
    assert root_body["name"] == "Строительство"
    assert root_body["parent_id"] is None
    assert root_body["keywords"] == ["фасад", "кровля"]
    assert root_body["children"] == []
    assert root_body["items_count"] == 0
    root_id = root_body["id"]

    duplicate = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": " строительство "}
    )
    assert duplicate.status_code == 409

    missing_parent = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": "Сирота", "parent_id": 99999}
    )
    assert missing_parent.status_code == 404

    invalid = await env.client.post(f"{API}/industries", headers=headers, json={"name": ""})
    assert invalid.status_code == 422

    child = await env.client.post(
        f"{API}/industries",
        headers=headers,
        json={"name": "Фасады", "parent_id": root_id, "keywords": ["фасад"]},
    )
    assert child.status_code == 201, child.text
    child_id = child.json()["id"]

    grandchild = await env.client.post(
        f"{API}/industries",
        headers=headers,
        json={"name": "Вентилируемые фасады", "parent_id": child_id, "keywords": ["вентфасад"]},
    )
    assert grandchild.status_code == 201, grandchild.text
    grandchild_id = grandchild.json()["id"]

    other_root = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": "Нефтехимия"}
    )
    assert other_root.status_code == 201
    other_id = other_root.json()["id"]

    same_name_other_parent = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": "Фасады", "parent_id": other_id}
    )
    assert same_name_other_parent.status_code == 201

    tree = await env.client.get(f"{API}/industries", headers=headers)
    assert tree.status_code == 200
    roots = tree.json()
    assert [node["name"] for node in roots] == ["Нефтехимия", "Строительство"]
    building = next(node for node in roots if node["id"] == root_id)
    assert [node["name"] for node in building["children"]] == ["Фасады"]
    assert building["children"][0]["children"][0]["id"] == grandchild_id

    detail = await env.client.get(f"{API}/industries/{root_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["children"][0]["children"][0]["id"] == grandchild_id
    assert (await env.client.get(f"{API}/industries/99999", headers=headers)).status_code == 404

    updated = await env.client.put(
        f"{API}/industries/{child_id}",
        headers=headers,
        json={
            "name": "Фасадные системы",
            "parent_id": root_id,
            "description": "Системы фасадов",
            "keywords": ["фасад", "вентфасад"],
        },
    )
    assert updated.status_code == 200, updated.text
    updated_body = updated.json()
    assert updated_body["name"] == "Фасадные системы"
    assert updated_body["description"] == "Системы фасадов"
    assert updated_body["keywords"] == ["фасад", "вентфасад"]
    assert updated_body["children"][0]["id"] == grandchild_id

    cycle = await env.client.put(
        f"{API}/industries/{root_id}",
        headers=headers,
        json={"name": "Строительство", "parent_id": grandchild_id},
    )
    assert cycle.status_code == 409
    self_parent = await env.client.put(
        f"{API}/industries/{root_id}",
        headers=headers,
        json={"name": "Строительство", "parent_id": root_id},
    )
    assert self_parent.status_code == 409

    moved = await env.client.put(
        f"{API}/industries/{child_id}",
        headers=headers,
        json={
            "name": "Фасадные системы",
            "parent_id": other_id,
            "description": "Системы фасадов",
            "keywords": ["фасад", "вентфасад"],
        },
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()["parent_id"] == other_id
    move_duplicate = await env.client.put(
        f"{API}/industries/{child_id}",
        headers=headers,
        json={"name": "Фасады", "parent_id": other_id},
    )
    assert move_duplicate.status_code == 409

    async with env.db.session_factory() as session:
        source = Source(
            key="industry_site",
            name="Сайт индустрии",
            base_url="https://industry.example/",
            start_urls=["https://industry.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([source, run])
        await session.flush()
        item_one = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://industry.example/product/1",
            name="Лента для вентилируемых фасадов",
            emails=[],
            phones=[],
            characteristics={},
            keywords=["алюминиевая лента"],
            score=10.0,
        )
        item_two = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://industry.example/product/2",
            name="Труба для нефтехимии",
            emails=[],
            phones=[],
            characteristics={},
            keywords=["алюминиевая труба"],
            score=8.0,
        )
        session.add_all([item_one, item_two])
        await session.commit()
        run_id = run.id
        item_one_id = item_one.id
        item_two_id = item_two.id

    linked = await env.client.put(
        f"{API}/items/{item_one_id}/industries",
        headers=headers,
        json={"industry_ids": [grandchild_id, grandchild_id]},
    )
    assert linked.status_code == 200, linked.text
    assert [entry["id"] for entry in linked.json()["industries"]] == [grandchild_id]

    unknown_link = await env.client.put(
        f"{API}/items/{item_one_id}/industries",
        headers=headers,
        json={"industry_ids": [99999]},
    )
    assert unknown_link.status_code == 422
    missing_item = await env.client.put(
        f"{API}/items/99999/industries", headers=headers, json={"industry_ids": []}
    )
    assert missing_item.status_code == 404

    linked_two = await env.client.put(
        f"{API}/items/{item_two_id}/industries",
        headers=headers,
        json={"industry_ids": [other_id]},
    )
    assert linked_two.status_code == 200

    by_root = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": root_id}
    )
    assert by_root.status_code == 200
    assert by_root.json()["total"] == 0

    by_child = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": child_id}
    )
    assert by_child.status_code == 200
    assert by_child.json()["total"] == 1
    assert by_child.json()["items"][0]["id"] == item_one_id
    assert by_child.json()["items"][0]["industries"][0]["id"] == grandchild_id

    by_other = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": other_id}
    )
    assert by_other.status_code == 200
    assert by_other.json()["total"] == 2
    assert {entry["id"] for entry in by_other.json()["items"]} == {item_one_id, item_two_id}

    by_run = await env.client.get(
        f"{API}/runs/{run_id}/items", headers=headers, params={"industry_id": other_id}
    )
    assert by_run.status_code == 200
    assert by_run.json()["total"] == 2

    unknown_filter = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": 99999}
    )
    assert unknown_filter.status_code == 200
    assert unknown_filter.json()["total"] == 0

    exported = await env.client.get(
        f"{API}/items/export",
        headers=headers,
        params={"industry_id": other_id, "format": "csv"},
    )
    assert exported.status_code == 200
    csv_text = exported.content.decode("utf-8-sig")
    assert "Сферы" in csv_text
    assert "Вентилируемые фасады" in csv_text
    assert "Труба для нефтехимии" in csv_text

    other_tree = await env.client.get(f"{API}/industries/{other_id}", headers=headers)
    other_node = other_tree.json()
    assert other_node["items_count"] == 2
    moved_node = next(node for node in other_node["children"] if node["id"] == child_id)
    assert moved_node["items_count"] == 1
    assert moved_node["children"][0]["items_count"] == 1

    delete_parent = await env.client.delete(f"{API}/industries/{other_id}", headers=headers)
    assert delete_parent.status_code == 409
    delete_parent_child = await env.client.delete(
        f"{API}/industries/{child_id}", headers=headers
    )
    assert delete_parent_child.status_code == 409
    delete_leaf = await env.client.delete(
        f"{API}/industries/{grandchild_id}", headers=headers
    )
    assert delete_leaf.status_code == 204
    assert (
        await env.client.delete(f"{API}/industries/{grandchild_id}", headers=headers)
    ).status_code == 404
    after_delete = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": other_id}
    )
    assert after_delete.json()["total"] == 1
    assert after_delete.json()["items"][0]["id"] == item_two_id
    item_after = await env.client.get(
        f"{API}/items", headers=headers, params={"q": "вентилируемых"}
    )
    assert item_after.json()["items"][0]["industries"] == []
    delete_child = await env.client.delete(f"{API}/industries/{child_id}", headers=headers)
    assert delete_child.status_code == 204


async def test_industries_reclassify_existing_items_and_preserve_manual(
    api_env: ApiEnv,
) -> None:
    env = api_env
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        source = Source(
            key="industry_reclass_site",
            name="Сайт пересчёта",
            base_url="https://reclass.example/",
            start_urls=["https://reclass.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([source, run])
        await session.flush()
        tape_item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://reclass.example/tape",
            name="Алюминиевая лента",
            emails=[],
            phones=[],
            characteristics={},
            keywords=["алюминиевая лента"],
            score=10.0,
        )
        facade_item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://reclass.example/facade",
            name="Лист для фасадов",
            emails=[],
            phones=[],
            characteristics={},
            keywords=["алюминиевый лист"],
            score=8.0,
        )
        session.add_all([tape_item, facade_item])
        await session.commit()
        tape_item_id = tape_item.id
        facade_item_id = facade_item.id

    facade = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": "Фасады", "keywords": ["фасад"]}
    )
    assert facade.status_code == 201, facade.text
    facade_id = facade.json()["id"]

    by_facade = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": facade_id}
    )
    assert by_facade.status_code == 200
    assert [entry["id"] for entry in by_facade.json()["items"]] == [facade_item_id]

    tape = await env.client.post(
        f"{API}/industries", headers=headers, json={"name": "Лента", "keywords": ["лента"]}
    )
    assert tape.status_code == 201, tape.text
    tape_id = tape.json()["id"]

    by_tape = await env.client.get(
        f"{API}/items", headers=headers, params={"industry_id": tape_id}
    )
    assert by_tape.status_code == 200
    assert [entry["id"] for entry in by_tape.json()["items"]] == [tape_item_id]

    manual_clear = await env.client.put(
        f"{API}/items/{facade_item_id}/industries",
        headers=headers,
        json={"industry_ids": []},
    )
    assert manual_clear.status_code == 200
    assert manual_clear.json()["industries"] == []

    changed = await env.client.put(
        f"{API}/industries/{tape_id}",
        headers=headers,
        json={"name": "Лента", "parent_id": None, "description": None, "keywords": ["фасад"]},
    )
    assert changed.status_code == 200, changed.text

    tape_items_after = await env.client.get(
        f"{API}/items", headers=headers, params={"q": "Алюминиевая лента"}
    )
    assert tape_items_after.json()["items"][0]["industries"] == []
    facade_search = await env.client.get(
        f"{API}/items", headers=headers, params={"q": "Лист для фасадов"}
    )
    assert facade_search.json()["items"][0]["industries"] == []

    manual_set = await env.client.put(
        f"{API}/items/{facade_item_id}/industries",
        headers=headers,
        json={"industry_ids": [facade_id]},
    )
    assert manual_set.status_code == 200
    assert [entry["id"] for entry in manual_set.json()["industries"]] == [facade_id]
    assert tape_item_id != facade_item_id


async def test_industry_sync_auto_links_only_updates_target_items(test_db: Any) -> None:
    from app.db.models import Industry, ItemIndustry
    from app.repositories.industries import IndustryRepository

    async with test_db.session_factory() as session:
        source = Source(
            key="sync_site",
            name="Сайт",
            base_url="https://sync.example/",
            start_urls=["https://sync.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        industry = Industry(name="Лента", keywords=["лента"])
        session.add_all([source, run, industry])
        await session.flush()
        item_one = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://sync.example/1",
            name="Лента 1",
            emails=[],
            phones=[],
            characteristics={},
            keywords=[],
            score=1.0,
        )
        item_two = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://sync.example/2",
            name="Лента 2",
            emails=[],
            phones=[],
            characteristics={},
            keywords=[],
            score=1.0,
        )
        session.add_all([item_one, item_two])
        await session.flush()
        session.add_all(
            [
                ItemIndustry(item_id=item_one.id, industry_id=industry.id, is_manual=False),
                ItemIndustry(item_id=item_two.id, industry_id=industry.id, is_manual=False),
            ]
        )
        await session.commit()
        item_one_id = item_one.id
        item_two_id = item_two.id

    async with test_db.session_factory() as session:
        repo = IndustryRepository(session)
        await repo.sync_auto_links({item_one_id: []})

    async with test_db.session_factory() as session:
        rows = (
            await session.execute(
                select(ItemIndustry.item_id, ItemIndustry.industry_id).where(
                    ItemIndustry.item_id.in_([item_one_id, item_two_id])
                )
            )
        ).all()
    assert rows == [(item_two_id, industry.id)]


async def test_industry_reclassify_keeps_product_contact_spheres(
    api_env: ApiEnv,
) -> None:
    env = api_env
    headers = await auth_headers(env)
    async with env.db.session_factory() as session:
        industry = Industry(name="Термообработка", keywords=[], parent_id=None)
        source = Source(
            key="contact_reclass_site",
            name="Сайт",
            base_url="https://reclass.example/",
            start_urls=["https://reclass.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([industry, source, run])
        await session.flush()
        item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://reclass.example/product/1",
            name="Деталь",
            description="Услуга: термообработка",
            emails=[],
            phones=[],
            characteristics={},
            keywords=[],
            score=1.0,
        )
        contact = Contact(
            run_id=run.id,
            company_id=None,
            email="client@reclass.example",
            phone=None,
            source_type="product",
            source_url="https://reclass.example/product/1",
            context_name="Деталь",
        )
        session.add_all([item, contact])
        await session.commit()
        industry_id = industry.id
        run_id = run.id
        contact_id = contact.id

    updated = await env.client.put(
        f"{API}/industries/{industry_id}",
        headers=headers,
        json={
            "name": "Термообработка",
            "parent_id": None,
            "description": None,
            "keywords": ["термообработка"],
        },
    )
    assert updated.status_code == 200, updated.text

    contacts = await env.client.get(
        f"{API}/contacts", headers=headers, params={"run_id": run_id}
    )
    assert contacts.status_code == 200
    item_contact = next(
        contact for contact in contacts.json()["items"] if contact["id"] == contact_id
    )
    assert industry_id in {entry["id"] for entry in item_contact["industries"]}


async def test_export_escapes_formula_values(api_env: ApiEnv) -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    env = api_env
    headers = await auth_headers(env)
    async with env.db.session_factory() as session:
        source = Source(
            key="export_site",
            name="Сайт экспорта",
            base_url="https://export.example/",
            start_urls=["https://export.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([source, run])
        await session.flush()
        session.add(
            Item(
                run_id=run.id,
                source_id=source.id,
                url="https://export.example/1",
                name="=1+1",
                article="+cmd",
                description="-2+3",
                email=None,
                phone="+7 (495) 123-45-67",
                emails=[],
                phones=[],
                characteristics={},
                keywords=[],
                score=1.0,
            )
        )
        await session.commit()

    csv_response = await env.client.get(
        f"{API}/items/export", headers=headers, params={"format": "csv"}
    )
    assert csv_response.status_code == 200
    csv_text = csv_response.content.decode("utf-8-sig")
    assert "'=1+1" in csv_text
    assert "'+cmd" in csv_text
    assert "'-2+3" in csv_text
    assert "+7 (495) 123-45-67" in csv_text
    assert "'+7 (495) 123-45-67" not in csv_text

    xlsx_response = await env.client.get(
        f"{API}/items/export", headers=headers, params={"format": "xlsx"}
    )
    assert xlsx_response.status_code == 200
    workbook = load_workbook(BytesIO(xlsx_response.content))
    sheet = workbook.active
    assert sheet.cell(row=2, column=2).value == "'=1+1"
    assert sheet.cell(row=2, column=2).data_type == "s"
    assert sheet.cell(row=2, column=3).value == "'+cmd"
    assert sheet.cell(row=2, column=5).value == "+7 (495) 123-45-67"
    assert sheet.cell(row=2, column=8).value == "'-2+3"


async def test_contacts_list_filters_and_export(api_env: ApiEnv) -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    env = api_env
    assert (await env.client.get(f"{API}/contacts")).status_code == 401
    assert (await env.client.get(f"{API}/contacts/export")).status_code == 401
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        company = Company(
            inn="7700000200",
            name="ООО Ромашка",
            website="https://romashka.example/",
            website_domain="romashka.example",
            emails=["info@romashka.example"],
            phones=[],
            origins=[],
        )
        run_one = CrawlRun(status="completed", trigger="manual", params={})
        run_two = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([company, run_one, run_two])
        await session.flush()
        session.add_all(
            [
                Contact(
                    run_id=run_one.id,
                    company_id=company.id,
                    email="info@romashka.example",
                    phone=None,
                    source_type="checko",
                    source_url="https://romashka.example/",
                    context_name="ООО Ромашка",
                ),
                Contact(
                    run_id=run_one.id,
                    company_id=None,
                    email="sales@product.example",
                    phone=None,
                    source_type="product",
                    source_url="https://product.example/catalog/1",
                    context_name="Алюминиевая лента",
                ),
                Contact(
                    run_id=run_one.id,
                    company_id=None,
                    email=None,
                    phone="+7 495 123-45-67",
                    source_type="product",
                    source_url="https://product.example/catalog/1",
                    context_name="Алюминиевая лента",
                ),
                Contact(
                    run_id=run_two.id,
                    company_id=company.id,
                    email="=evil@example.ru",
                    phone=None,
                    source_type="company_site",
                    source_url="https://romashka.example/contacts",
                    context_name="ООО Ромашка",
                ),
            ]
        )
        await session.commit()
        run_one_id = run_one.id
        run_two_id = run_two.id
        company_id = company.id

    listed = await env.client.get(
        f"{API}/contacts", headers=headers, params={"run_id": run_one_id}
    )
    assert listed.status_code == 200
    body = listed.json()
    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == sorted(
        [item["id"] for item in body["items"]], reverse=True
    )
    by_email = {item["email"]: item for item in body["items"] if item["email"]}
    assert by_email["info@romashka.example"]["company_id"] == company_id
    assert by_email["info@romashka.example"]["company_name"] == "ООО Ромашка"
    assert by_email["info@romashka.example"]["source_type"] == "checko"
    assert by_email["sales@product.example"]["company_id"] is None
    assert by_email["sales@product.example"]["company_name"] is None
    assert by_email["sales@product.example"]["context_name"] == "Алюминиевая лента"
    assert by_email["sales@product.example"]["source_url"] == (
        "https://product.example/catalog/1"
    )
    phone_item = next(item for item in body["items"] if item["phone"])
    assert phone_item["email"] is None
    assert phone_item["source_type"] == "product"

    only_product = await env.client.get(
        f"{API}/contacts",
        headers=headers,
        params={"run_id": run_one_id, "source_type": "product"},
    )
    assert only_product.status_code == 200
    assert only_product.json()["total"] == 2

    email_only = await env.client.get(
        f"{API}/contacts",
        headers=headers,
        params={"run_id": run_one_id, "email_only": True},
    )
    assert email_only.status_code == 200
    assert email_only.json()["total"] == 2
    assert all(item["email"] for item in email_only.json()["items"])

    by_company_name = await env.client.get(
        f"{API}/contacts",
        headers=headers,
        params={"run_id": run_one_id, "q": "ромАШка"},
    )
    assert by_company_name.status_code == 200
    assert by_company_name.json()["total"] == 1
    assert by_company_name.json()["items"][0]["email"] == "info@romashka.example"

    by_domain = await env.client.get(
        f"{API}/contacts", headers=headers, params={"q": "product.example"}
    )
    assert by_domain.status_code == 200
    assert by_domain.json()["total"] == 2

    by_source_company = await env.client.get(
        f"{API}/contacts",
        headers=headers,
        params={"source_type": "company_site"},
    )
    assert by_source_company.status_code == 200
    assert by_source_company.json()["total"] == 1

    paged = await env.client.get(
        f"{API}/contacts",
        headers=headers,
        params={"run_id": run_one_id, "limit": 1, "offset": 1},
    )
    assert paged.status_code == 200
    assert paged.json()["total"] == 3
    assert len(paged.json()["items"]) == 1

    csv_response = await env.client.get(
        f"{API}/contacts/export",
        headers=headers,
        params={"run_id": run_one_id, "format": "csv"},
    )
    assert csv_response.status_code == 200
    expected_contacts = f"Контакты_{date.today():%d_%m_%Y}.csv"
    assert f"filename*=UTF-8''{quote(expected_contacts)}" in csv_response.headers[
        "content-disposition"
    ]
    csv_text = csv_response.content.decode("utf-8-sig")
    header_line = csv_text.splitlines()[0]
    assert header_line.startswith("ID,E-mail,Телефон,Компания,Источник,Контекст")
    assert "sales@product.example" in csv_text
    assert "Алюминиевая лента" in csv_text
    assert "Товар" in csv_text
    assert "Checko" in csv_text
    assert "ООО Ромашка" in csv_text

    filtered_csv = await env.client.get(
        f"{API}/contacts/export",
        headers=headers,
        params={"run_id": run_one_id, "email_only": True, "format": "csv"},
    )
    assert filtered_csv.status_code == 200
    filtered_text = filtered_csv.content.decode("utf-8-sig")
    assert "sales@product.example" in filtered_text
    assert "+7 495 123-45-67" not in filtered_text

    xlsx_response = await env.client.get(
        f"{API}/contacts/export",
        headers=headers,
        params={"run_id": run_two_id, "format": "xlsx"},
    )
    assert xlsx_response.status_code == 200
    workbook = load_workbook(BytesIO(xlsx_response.content))
    assert workbook.active.title == "contacts"
    sheet = workbook.active
    assert sheet.cell(row=1, column=2).value == "E-mail"
    assert sheet.cell(row=2, column=2).value == "'=evil@example.ru"
    assert sheet.cell(row=2, column=2).data_type == "s"
    assert sheet.cell(row=2, column=5).value == "Сайт компании"


async def test_mailing_attachments_upload_and_send(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64

    env = api_env
    headers = await auth_headers(env)
    sent: list[dict[str, object]] = []

    async def fake_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        sent.append(
            {
                "to_email": to_email,
                "attachments": attachments or [],
                "body_html": body_html,
            }
        )

    monkeypatch.setattr("app.services.mailing_service.send_email", fake_send_email)

    assert (await env.client.post(f"{API}/mailings/attachments", json={})).status_code == 401
    pdf_bytes = b"%PDF-1.4 test presentation"
    upload_one = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={
            "filename": "presentation.pdf",
            "content_type": "application/pdf",
            "data_base64": base64.b64encode(pdf_bytes).decode("ascii"),
        },
    )
    assert upload_one.status_code == 201, upload_one.text
    attachment_one = upload_one.json()
    assert attachment_one["filename"] == "presentation.pdf"
    assert attachment_one["content_type"] == "application/pdf"
    assert attachment_one["size"] == len(pdf_bytes)
    assert "data" not in attachment_one
    attachment_one_id = attachment_one["id"]

    docx_bytes = b"PK\x03\x04 fake docx"
    docx_content_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    upload_two = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={
            "filename": "C:\\files\\offer.docx",
            "content_type": docx_content_type,
            "data_base64": "data:application/octet-stream;base64,"
            + base64.b64encode(docx_bytes).decode("ascii"),
        },
    )
    assert upload_two.status_code == 201, upload_two.text
    attachment_two = upload_two.json()
    assert attachment_two["filename"] == "offer.docx"
    assert attachment_two["size"] == len(docx_bytes)
    attachment_two_id = attachment_two["id"]

    invalid = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={"filename": "bad.pdf", "data_base64": "%%%not-base64%%%"},
    )
    assert invalid.status_code == 422

    created = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "КП с вложением",
            "subject": "Предложение",
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [attachment_one_id, attachment_two_id],
            "action": "send",
        },
    )
    assert created.status_code == 201, created.text
    created_body = created.json()
    assert created_body["status"] == "queued"
    assert created_body["recipients"][0]["status"] == "pending"
    assert created_body["attachments_count"] == 2
    assert [item["filename"] for item in created_body["attachments"]] == [
        "presentation.pdf",
        "offer.docx",
    ]
    assert created_body["attachments"][0]["size"] == len(pdf_bytes)
    assert await run_mailing_jobs(env) == 1
    detail = await env.client.get(f"{API}/mailings/{created_body['id']}", headers=headers)
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["status"] == "completed"
    assert detail_body["sent_count"] == 1
    assert detail_body["recipients"][0]["status"] == "sent"
    assert sent and sent[0]["to_email"] == "klavrenuk@yandex.ru"
    sent_attachments = sent[0]["attachments"]
    assert sent_attachments == [
        {
            "filename": "presentation.pdf",
            "data_base64": base64.b64encode(pdf_bytes).decode("ascii"),
        },
        {
            "filename": "offer.docx",
            "data_base64": base64.b64encode(docx_bytes).decode("ascii"),
        },
    ]
    email_html = str(sent[0]["body_html"])
    assert "Ступинский Торговый Дом" in email_html
    assert "Вложения" in email_html
    assert "presentation.pdf" in email_html
    assert "offer.docx" in email_html
    assert "Предложение" in email_html

    listed = await env.client.get(f"{API}/mailings", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["items"][0]["attachments_count"] == 2

    unknown_attachment = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Ошибка вложения",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [999999],
            "action": "send",
        },
    )
    assert unknown_attachment.status_code == 422
    assert "Вложения не найдены" in unknown_attachment.json()["detail"]

    upload_three = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={
            "filename": "slides.pptx",
            "content_type": "application/vnd.ms-powerpoint",
            "data_base64": base64.b64encode(b"slides").decode("ascii"),
        },
    )
    assert upload_three.status_code == 201
    attachment_three_id = upload_three.json()["id"]

    draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Черновик с вложением",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [attachment_three_id],
            "action": "draft",
        },
    )
    assert draft.status_code == 201, draft.text
    draft_id = draft.json()["id"]
    assert draft.json()["attachments_count"] == 1
    assert draft.json()["attachments"][0]["filename"] == "slides.pptx"

    already_attached = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Чужое вложение",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [attachment_three_id],
            "action": "send",
        },
    )
    assert already_attached.status_code == 422
    assert "уже привязано" in already_attached.json()["detail"]

    sent_draft = await env.client.put(
        f"{API}/mailings/{draft_id}",
        headers=headers,
        json={
            "title": "Черновик с вложением",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [attachment_three_id],
            "action": "send",
        },
    )
    assert sent_draft.status_code == 200, sent_draft.text
    assert sent_draft.json()["status"] == "queued"
    assert sent_draft.json()["attachments_count"] == 1
    assert await run_mailing_jobs(env) == 1
    sent_draft_detail = await env.client.get(
        f"{API}/mailings/{draft_id}", headers=headers
    )
    assert sent_draft_detail.json()["status"] == "completed"
    assert sent_draft_detail.json()["sent_count"] == 1
    assert sent[-1]["attachments"] == [
        {
            "filename": "slides.pptx",
            "data_base64": base64.b64encode(b"slides").decode("ascii"),
        }
    ]

    orphan_upload = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={
            "filename": "orphan.pdf",
            "content_type": "application/pdf",
            "data_base64": base64.b64encode(b"orphan").decode("ascii"),
        },
    )
    assert orphan_upload.status_code == 201
    orphan_id = orphan_upload.json()["id"]

    deleted_orphan = await env.client.delete(
        f"{API}/mailings/attachments/{orphan_id}",
        headers=headers,
    )
    assert deleted_orphan.status_code == 204
    deleted_again = await env.client.delete(
        f"{API}/mailings/attachments/{orphan_id}",
        headers=headers,
    )
    assert deleted_again.status_code == 404
    delete_attached = await env.client.delete(
        f"{API}/mailings/attachments/{attachment_three_id}",
        headers=headers,
    )
    assert delete_attached.status_code == 409


async def test_mailing_image_upload_and_public_serve(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
    )
    png_base64 = base64.b64encode(png_bytes).decode("ascii")

    assert (
        await env.client.post(
            f"{API}/mailings/images",
            json={"filename": "photo.png", "data_base64": png_base64},
        )
    ).status_code == 401

    uploaded = await env.client.post(
        f"{API}/mailings/images",
        headers=headers,
        json={
            "filename": "photo.png",
            "content_type": "image/png",
            "data_base64": png_base64,
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    uploaded_body = uploaded.json()
    image_url = uploaded_body["url"]
    assert "/api/v1/mailings/images/" in image_url
    token = image_url.rsplit("/", 1)[-1]

    served = await env.client.get(f"{API}/mailings/images/{token}")
    assert served.status_code == 200
    assert served.content == png_bytes
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "immutable" in served.headers["cache-control"]

    missing = await env.client.get(f"{API}/mailings/images/unknown-token")
    assert missing.status_code == 404

    invalid = await env.client.post(
        f"{API}/mailings/images",
        headers=headers,
        json={
            "filename": "notes.txt",
            "content_type": "image/png",
            "data_base64": base64.b64encode(b"not an image").decode("ascii"),
        },
    )
    assert invalid.status_code == 422
    assert "Формат изображения" in invalid.json()["detail"]


async def test_contacts_industry_classification_filter_and_export(api_env: ApiEnv) -> None:
    from app.services.industry_service import IndustryService

    env = api_env
    headers = await auth_headers(env)
    async with env.db.session_factory() as session:
        construction = Industry(name="Строительство", keywords=[])
        facades = Industry(
            name="фасадные системы",
            parent_id=None,
            keywords=["фасад", "фасадный"],
        )
        shipbuilding = Industry(name="Судостроение", keywords=["судостроение"])
        session.add_all([construction, shipbuilding])
        await session.flush()
        facades.parent_id = construction.id
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([facades, run])
        await session.flush()
        fasad_contact = Contact(
            run_id=run.id,
            email="fasad@example.ru",
            source_type="product",
            source_url="https://example.ru/fasady",
            context_name="Алюминиевые фасадные системы",
        )
        sud_contact = Contact(
            run_id=run.id,
            email="sud@example.ru",
            source_type="product",
            source_url="https://example.ru/suda",
            context_name="Листы для судостроения",
        )
        other_contact = Contact(
            run_id=run.id,
            phone="+7 495 000-00-01",
            source_type="product",
            source_url="https://example.ru/other",
            context_name="Прочее оборудование",
        )
        session.add_all([fasad_contact, sud_contact, other_contact])
        await session.commit()
        construction_id = construction.id
        facades_id = facades.id
        shipbuilding_id = shipbuilding.id
        fasad_contact_id = fasad_contact.id

        await IndustryService(session).reclassify_items()

    async with env.db.session_factory() as session:
        links = list(
            (
                await session.scalars(
                    select(ContactIndustry).where(
                        ContactIndustry.contact_id.in_(
                            [fasad_contact_id, sud_contact.id, other_contact.id]
                        )
                    )
                )
            ).all()
        )
    links_by_contact: dict[int, set[int]] = {}
    for link in links:
        links_by_contact.setdefault(link.contact_id, set()).add(link.industry_id)
    assert links_by_contact.get(fasad_contact_id) == {facades_id}
    assert links_by_contact.get(sud_contact.id) == {shipbuilding_id}
    assert other_contact.id not in links_by_contact

    by_parent = await env.client.get(
        f"{API}/contacts", headers=headers, params={"industry_id": construction_id}
    )
    assert by_parent.status_code == 200
    body = by_parent.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["email"] == "fasad@example.ru"
    assert item["industries"] == [{"id": facades_id, "name": "фасадные системы"}]

    by_child = await env.client.get(
        f"{API}/contacts", headers=headers, params={"industry_id": facades_id}
    )
    assert by_child.status_code == 200
    assert by_child.json()["total"] == 1

    by_ship = await env.client.get(
        f"{API}/contacts", headers=headers, params={"industry_id": shipbuilding_id}
    )
    assert by_ship.status_code == 200
    assert by_ship.json()["items"][0]["email"] == "sud@example.ru"

    missing_industry = await env.client.get(
        f"{API}/contacts", headers=headers, params={"industry_id": 999999}
    )
    assert missing_industry.status_code == 200
    assert missing_industry.json()["total"] == 0

    export_response = await env.client.get(
        f"{API}/contacts/export",
        headers=headers,
        params={"industry_id": construction_id, "format": "csv"},
    )
    assert export_response.status_code == 200
    export_text = export_response.content.decode("utf-8-sig")
    assert "Сферы" in export_text.splitlines()[0]
    assert "fasad@example.ru" in export_text
    assert "фасадные системы" in export_text
    assert "sud@example.ru" not in export_text


async def test_cancel_finished_run_is_not_accepted(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)
    created = await env.client.post(f"{API}/runs", headers=headers, json={})
    assert created.status_code == 201
    run_id = created.json()["id"]

    async with env.db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        run.status = "completed"
        await session.commit()

    response = await env.client.post(f"{API}/runs/{run_id}/cancel", headers=headers)
    assert response.status_code == 200
    assert response.json()["cancel_requested"] is False
    assert f"run:{run_id}:cancel" not in env.redis.values


async def test_search_settings_concurrent_saves_are_serialized(api_env: ApiEnv) -> None:
    import asyncio

    env = api_env
    headers = await auth_headers(env)
    seeded = await env.client.get(f"{API}/search-settings", headers=headers)
    assert seeded.status_code == 200

    async def save(comment: str) -> httpx.Response:
        return await env.client.put(
            f"{API}/search-settings",
            headers=headers,
            json={"config": valid_search_config(), "comment": comment},
        )

    first, second = await asyncio.gather(save("A"), save("B"))
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert sorted([first.json()["version"], second.json()["version"]]) == [2, 3]

    history = await env.client.get(f"{API}/search-settings/history", headers=headers)
    assert history.status_code == 200
    body = history.json()
    assert body["total"] == 3
    assert sum(1 for item in body["items"] if item["is_active"]) == 1


async def test_mailings_bitrix_send_draft_validation_and_history(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env
    sent_letters: list[dict[str, str]] = []

    async def fake_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        sent_letters.append(
            {
                "to_email": to_email,
                "to_name": to_name or "",
                "subject": subject,
                "body_html": body_html,
            }
        )

    monkeypatch.setattr("app.services.mailing_service.send_email", fake_send_email)
    assert (await env.client.get(f"{API}/mailings")).status_code == 401
    assert (await env.client.get(f"{API}/mailings/recipients")).status_code == 401
    headers = await auth_headers(env)

    recipients_resp = await env.client.get(f"{API}/mailings/recipients", headers=headers)
    assert recipients_resp.status_code == 200
    contacts = recipients_resp.json()
    assert len(contacts) == 1
    assert contacts[0]["email"] == "klavrenuk@yandex.ru"
    assert contacts[0]["bitrix_id"] == "hardcoded"
    assert contacts[0]["name"] == "klavrenuk"

    async with env.db.session_factory() as session:
        source = Source(
            key="mailing_site",
            name="Сайт",
            base_url="https://mailing.example/",
            start_urls=["https://mailing.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        company = Company(
            inn="7700000300",
            name="ООО Клиент",
            website="https://client.example/",
            website_domain="client.example",
            emails=["client@client.example"],
            phones=[],
            origins=[],
        )
        session.add_all([source, run, company])
        await session.flush()
        item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://mailing.example/product/1",
            name="Алюминиевая лента",
            article="ART-1",
            emails=[],
            phones=[],
            characteristics={"Толщина": "0.5"},
            keywords=[],
            score=5.0,
        )
        contact_company = Contact(
            run_id=run.id,
            company_id=company.id,
            email="client@client.example",
            phone=None,
            source_type="checko",
            source_url="https://client.example/",
            context_name="ООО Клиент",
        )
        contact_product = Contact(
            run_id=run.id,
            company_id=None,
            email="sales@client.example",
            phone=None,
            source_type="product",
            source_url="https://mailing.example/product/1",
            context_name="Алюминиевая лента",
        )
        contact_phone_only = Contact(
            run_id=run.id,
            company_id=None,
            email=None,
            phone="+7 495 000-00-00",
            source_type="product",
            source_url="https://mailing.example/product/1",
            context_name="Алюминиевая лента",
        )
        session.add_all([item, contact_company, contact_product, contact_phone_only])
        await session.commit()
        item_id = item.id
        contact_company_id = contact_company.id
        contact_product_id = contact_product.id
        contact_phone_only_id = contact_phone_only.id

    created = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "КП для клиентов",
            "subject": "Алюминиевая лента",
            "body": "<p><strong>Здравствуйте!</strong> Предлагаем ленту.</p>",
            "emails": ["Klavrenuk@Yandex.ru"],
            "item_ids": [item_id],
            "action": "send",
        },
    )
    assert created.status_code == 201, created.text
    created_body = created.json()
    mailing_id = created_body["id"]
    assert created_body["status"] == "queued"
    assert created_body["created_by"] == "admin"
    assert created_body["recipients_count"] == 1
    assert created_body["items_count"] == 1
    assert [recipient["email"] for recipient in created_body["recipients"]] == [
        "klavrenuk@yandex.ru"
    ]
    assert created_body["recipients"][0]["bitrix_id"] == "hardcoded"
    assert created_body["recipients"][0]["status"] == "pending"
    assert created_body["items"][0]["item_id"] == item_id
    assert created_body["items"][0]["name"] == "Алюминиевая лента"
    assert created_body["items"][0]["article"] == "ART-1"
    assert created_body["items"][0]["characteristics"] == {"Толщина": "0.5"}
    assert await run_mailing_jobs(env) == 1
    detail = await env.client.get(f"{API}/mailings/{mailing_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "completed"
    assert body["sent_count"] == 1
    assert body["started_at"] and body["finished_at"]
    assert all(recipient["status"] == "sent" for recipient in body["recipients"])
    assert all(recipient["sent_at"] for recipient in body["recipients"])
    assert any("Письмо отправлено через Битрикс24" in log["message"] for log in body["logs"])
    assert sent_letters and sent_letters[0]["subject"] == "Алюминиевая лента"
    assert sent_letters[0]["to_email"] == "klavrenuk@yandex.ru"
    email_html = sent_letters[0]["body_html"]
    assert "Ступинский Торговый Дом" in email_html
    assert "Алюминиевая лента" in email_html
    assert "Здравствуйте!" in email_html
    assert "font-weight:bold" in email_html

    listed = await env.client.get(f"{API}/mailings", headers=headers)
    assert listed.status_code == 200
    listed_body = listed.json()
    assert listed_body["total"] == 1
    assert listed_body["items"][0]["id"] == mailing_id
    assert listed_body["items"][0]["items_count"] == 1
    assert body["subject"] == "Алюминиевая лента"

    missing_title = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "action": "send",
        },
    )
    assert missing_title.status_code == 422
    missing_subject = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "emails": ["klavrenuk@yandex.ru"],
            "action": "send",
        },
    )
    assert missing_subject.status_code == 422
    no_recipients = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={"title": "Название", "subject": "Тема", "action": "send"},
    )
    assert no_recipients.status_code == 422
    legacy_recipient_ids_only = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "subject": "Тема",
            "recipient_ids": [1],
            "action": "send",
        },
    )
    assert legacy_recipient_ids_only.status_code == 422
    invalid_email = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "subject": "Тема",
            "emails": ["not-an-email"],
            "action": "send",
        },
    )
    assert invalid_email.status_code == 422
    unknown_contact = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "subject": "Тема",
            "contact_ids": [999999],
            "action": "send",
        },
    )
    assert unknown_contact.status_code == 422
    phone_only_contact = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "subject": "Тема",
            "contact_ids": [contact_phone_only_id],
            "action": "send",
        },
    )
    assert phone_only_contact.status_code == 422
    assert "нет e-mail" in phone_only_contact.json()["detail"]
    unknown_item = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Название",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "item_ids": [999999],
            "action": "send",
        },
    )
    assert unknown_item.status_code == 422
    assert len(sent_letters) == 1

    multi = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "КП по контактам",
            "subject": "Предложение",
            "emails": ["klavrenuk@yandex.ru", "sales@client.example"],
            "contact_ids": [contact_company_id, contact_product_id],
            "action": "send",
        },
    )
    assert multi.status_code == 201, multi.text
    multi_created = multi.json()
    multi_id = multi_created["id"]
    assert multi_created["status"] == "queued"
    assert multi_created["recipients_count"] == 3
    recipients_by_email = {
        recipient["email"]: recipient for recipient in multi_created["recipients"]
    }
    assert set(recipients_by_email) == {
        "client@client.example",
        "sales@client.example",
        "klavrenuk@yandex.ru",
    }
    assert recipients_by_email["client@client.example"]["bitrix_id"] == (
        f"contact:{contact_company_id}"
    )
    assert recipients_by_email["client@client.example"]["name"] == "ООО Клиент"
    assert recipients_by_email["sales@client.example"]["bitrix_id"] == (
        f"contact:{contact_product_id}"
    )
    assert recipients_by_email["sales@client.example"]["name"] == "Алюминиевая лента"
    assert recipients_by_email["klavrenuk@yandex.ru"]["bitrix_id"] == "hardcoded"
    assert all(
        recipient["status"] == "pending" for recipient in multi_created["recipients"]
    )
    assert await run_mailing_jobs(env) == 1
    multi_detail = await env.client.get(f"{API}/mailings/{multi_id}", headers=headers)
    multi_body = multi_detail.json()
    assert multi_body["status"] == "completed"
    assert multi_body["sent_count"] == 3
    assert multi_body["error_count"] == 0
    assert all(
        recipient["status"] == "sent" for recipient in multi_body["recipients"]
    )
    assert [letter["to_email"] for letter in sent_letters[1:]] == [
        "client@client.example",
        "sales@client.example",
        "klavrenuk@yandex.ru",
    ]
    assert len(sent_letters) == 4

    draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Черновик",
            "subject": "Тема черновика",
            "action": "draft",
        },
    )
    assert draft.status_code == 201, draft.text
    draft_body = draft.json()
    draft_id = draft_body["id"]
    assert draft_body["status"] == "draft"
    assert draft_body["recipients_count"] == 0
    assert draft_body["sent_count"] == 0
    assert draft_body["recipients"] == []

    edited = await env.client.put(
        f"{API}/mailings/{draft_id}",
        headers=headers,
        json={
            "title": "Черновик",
            "subject": "Тема черновика",
            "body": "Текст",
            "emails": ["klavrenuk@yandex.ru"],
            "item_ids": [item_id],
            "action": "draft",
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "draft"
    assert edited.json()["recipients"][0]["email"] == "klavrenuk@yandex.ru"
    assert edited.json()["recipients"][0]["status"] == "pending"
    assert edited.json()["recipients_count"] == 1

    sent_draft = await env.client.put(
        f"{API}/mailings/{draft_id}",
        headers=headers,
        json={
            "title": "Черновик",
            "subject": "Тема черновика",
            "body": "Текст",
            "emails": ["klavrenuk@yandex.ru"],
            "item_ids": [item_id],
            "action": "send",
        },
    )
    assert sent_draft.status_code == 200, sent_draft.text
    assert sent_draft.json()["status"] == "queued"
    assert sent_draft.json()["recipients"][0]["email"] == "klavrenuk@yandex.ru"
    assert sent_draft.json()["recipients"][0]["status"] == "pending"
    assert await run_mailing_jobs(env) == 1
    sent_draft_detail = await env.client.get(
        f"{API}/mailings/{draft_id}", headers=headers
    )
    assert sent_draft_detail.json()["status"] == "completed"
    assert sent_draft_detail.json()["sent_count"] == 1
    assert sent_draft_detail.json()["recipients"][0]["status"] == "sent"
    assert len(sent_letters) == 5

    edit_completed = await env.client.put(
        f"{API}/mailings/{draft_id}",
        headers=headers,
        json={
            "title": "Нельзя",
            "subject": "Нельзя",
            "emails": ["klavrenuk@yandex.ru"],
            "action": "send",
        },
    )
    assert edit_completed.status_code == 409
    delete_completed = await env.client.delete(
        f"{API}/mailings/{draft_id}", headers=headers
    )
    assert delete_completed.status_code == 409

    another_draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={"title": "Удалить", "subject": "Тема", "action": "draft"},
    )
    assert another_draft.status_code == 201
    delete_draft = await env.client.delete(
        f"{API}/mailings/{another_draft.json()['id']}", headers=headers
    )
    assert delete_draft.status_code == 204
    assert (
        await env.client.get(f"{API}/mailings/{another_draft.json()['id']}", headers=headers)
    ).status_code == 404
    assert (await env.client.delete(f"{API}/mailings/999999", headers=headers)).status_code == 404


async def test_mailing_with_companies_content(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env
    sent_letters: list[dict[str, str]] = []

    async def fake_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        sent_letters.append(
            {
                "to_email": to_email,
                "to_name": to_name or "",
                "subject": subject,
                "body_html": body_html,
            }
        )

    monkeypatch.setattr("app.services.mailing_service.send_email", fake_send_email)
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        company = Company(
            inn="7700000123",
            name="ООО Ромашка",
            okved_main="23.20",
            okved_codes=["23.20"],
            region="Москва",
            website="https://romashka.example/",
            website_domain="romashka.example",
            emails=["info@romashka.example"],
            phones=["+74951234567"],
            origins=[{"provider": "manual"}],
        )
        source = Source(
            key="mailing_both_site",
            name="Сайт",
            base_url="https://both.example/",
            start_urls=["https://both.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([company, source, run])
        await session.flush()
        item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://both.example/product/1",
            name="Алюминиевая лента",
            article="ART-1",
            emails=[],
            phones=[],
            characteristics={},
            keywords=[],
            score=5.0,
        )
        session.add(item)
        await session.commit()
        company_id = company.id
        item_id = item.id

    created = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Рассылка по компаниям и товарам",
            "subject": "Предложение для компаний",
            "emails": ["klavrenuk@yandex.ru"],
            "company_ids": [company_id],
            "item_ids": [item_id],
            "action": "send",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "queued"
    assert body["companies_count"] == 1
    assert body["items_count"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["item_id"] == item_id
    assert body["items"][0]["name"] == "Алюминиевая лента"
    assert len(body["companies"]) == 1
    snapshot = body["companies"][0]
    assert snapshot["company_id"] == company_id
    assert snapshot["name"] == "ООО Ромашка"
    assert snapshot["inn"] == "7700000123"
    assert snapshot["website"] == "https://romashka.example/"
    assert snapshot["region"] == "Москва"
    assert snapshot["emails"] == ["info@romashka.example"]
    assert snapshot["phones"] == ["+74951234567"]
    assert await run_mailing_jobs(env) == 1
    detail = await env.client.get(f"{API}/mailings/{body['id']}", headers=headers)
    assert detail.json()["status"] == "completed"
    assert detail.json()["sent_count"] == 1
    assert len(sent_letters) == 1
    email_html = sent_letters[0]["body_html"]
    assert "Ступинский Торговый Дом" in email_html
    assert "Предложение для компаний" in email_html

    listed = await env.client.get(f"{API}/mailings", headers=headers)
    assert listed.status_code == 200
    row = next(item for item in listed.json()["items"] if item["id"] == body["id"])
    assert row["companies_count"] == 1
    assert row["items_count"] == 1

    unknown_company = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Ошибка",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "company_ids": [999999],
            "action": "send",
        },
    )
    assert unknown_company.status_code == 422

    draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Черновик по компаниям",
            "subject": "Тема",
            "company_ids": [company_id],
            "action": "draft",
        },
    )
    assert draft.status_code == 201, draft.text
    assert draft.json()["companies_count"] == 1
    assert draft.json()["status"] == "draft"


async def test_mailing_delivery_failure_and_partial_async(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env

    async def failing_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        raise BitrixError('Email send error. "From" is not found')

    monkeypatch.setattr("app.services.mailing_service.send_email", failing_send_email)
    headers = await auth_headers(env)

    no_recipients = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={"title": "Ошибка отправки", "subject": "Тема", "action": "send"},
    )
    assert no_recipients.status_code == 422
    response = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Ошибка отправки",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "action": "send",
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "queued"
    assert await run_mailing_jobs(env) == 1

    listed = await env.client.get(f"{API}/mailings", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    row = listed.json()["items"][0]
    assert row["status"] == "failed"
    assert row["recipients_count"] == 1
    assert row["sent_count"] == 0
    assert row["error_count"] == 1
    assert "From" in row["error_message"]

    detail = await env.client.get(f"{API}/mailings/{row['id']}", headers=headers)
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["recipients"][0]["email"] == "klavrenuk@yandex.ru"
    assert detail_body["recipients"][0]["status"] == "failed"
    assert "From" in detail_body["recipients"][0]["error"]
    assert any(
        "Ошибка отправки через Битрикс24" in log["message"]
        for log in detail_body["logs"]
    )

    draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={"title": "Черновик с ошибкой", "subject": "Тема", "action": "draft"},
    )
    assert draft.status_code == 201
    draft_id = draft.json()["id"]
    failed_draft = await env.client.put(
        f"{API}/mailings/{draft_id}",
        headers=headers,
        json={
            "title": "Черновик с ошибкой",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru"],
            "action": "send",
        },
    )
    assert failed_draft.status_code == 200
    assert failed_draft.json()["status"] == "queued"
    assert await run_mailing_jobs(env) == 1
    retried = await env.client.get(f"{API}/mailings/{draft_id}", headers=headers)
    assert retried.status_code == 200
    assert retried.json()["status"] == "failed"
    assert retried.json()["error_count"] == 1
    assert retried.json()["recipients"][0]["status"] == "failed"

    async def partial_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        if to_email == "bad@example.ru":
            raise BitrixError("Битрикс24: Email send error")

    monkeypatch.setattr("app.services.mailing_service.send_email", partial_send_email)
    partial = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Частичная отправка",
            "subject": "Тема",
            "emails": ["klavrenuk@yandex.ru", "bad@example.ru"],
            "action": "send",
        },
    )
    assert partial.status_code == 201, partial.text
    assert partial.json()["status"] == "queued"
    assert await run_mailing_jobs(env) == 1
    partial_detail = await env.client.get(
        f"{API}/mailings/{partial.json()['id']}", headers=headers
    )
    partial_body = partial_detail.json()
    assert partial_body["status"] == "completed"
    assert partial_body["recipients_count"] == 2
    assert partial_body["sent_count"] == 1
    assert partial_body["error_count"] == 1
    assert "bad@example.ru" in partial_body["error_message"]
    partial_recipients = {
        recipient["email"]: recipient for recipient in partial_body["recipients"]
    }
    assert partial_recipients["klavrenuk@yandex.ru"]["status"] == "sent"
    assert partial_recipients["bad@example.ru"]["status"] == "failed"
    assert any(
        "Ошибка отправки через Битрикс24 на bad@example.ru" in log["message"]
        for log in partial_body["logs"]
    )


async def test_mailing_resume_does_not_resend_sent_recipients(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env
    sent_emails: list[str] = []

    async def fake_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        sent_emails.append(to_email)

    monkeypatch.setattr("app.services.mailing_service.send_email", fake_send_email)
    headers = await auth_headers(env)
    created = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Повтор после сбоя",
            "subject": "Тема",
            "emails": ["first@example.ru", "second@example.ru"],
            "action": "send",
        },
    )
    assert created.status_code == 201, created.text
    mailing_id = created.json()["id"]
    assert created.json()["status"] == "queued"

    async with env.db.session_factory() as session:
        mailing = await session.scalar(
            select(Mailing)
            .where(Mailing.id == mailing_id)
            .options(selectinload(Mailing.recipients))
        )
        assert mailing is not None
        assert [recipient.status for recipient in mailing.recipients] == [
            "pending",
            "pending",
        ]
        mailing.status = "running"
        mailing.recipients[0].status = "sent"
        mailing.recipients[1].status = "sending"
        await session.commit()

    assert await run_mailing_jobs(env) == 1
    assert sent_emails == []
    detail = await env.client.get(f"{API}/mailings/{mailing_id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "completed"
    assert body["sent_count"] == 1
    assert body["error_count"] == 1
    recipients = {recipient["email"]: recipient for recipient in body["recipients"]}
    assert recipients["first@example.ru"]["status"] == "sent"
    assert recipients["second@example.ru"]["status"] == "failed"
    assert "прервана" in (recipients["second@example.ru"]["error"] or "")


async def test_mailings_filters_sorting_search_and_stats(
    api_env: ApiEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = api_env

    async def fake_send_email(
        settings: Settings,
        *,
        to_email: str,
        to_name: str | None = None,
        subject: str,
        body_html: str,
        attachments: list[dict[str, str]] | None = None,
    ) -> None:
        return None

    monkeypatch.setattr("app.services.mailing_service.send_email", fake_send_email)
    headers = await auth_headers(env)

    async with env.db.session_factory() as session:
        company = Company(
            inn="7700000999",
            name="ООО Фильтр",
            emails=[],
            phones=[],
            origins=[],
        )
        source = Source(
            key="mailing_filter_site",
            name="Сайт",
            base_url="https://filter.example/",
            start_urls=["https://filter.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        session.add_all([company, source, run])
        await session.flush()
        item = Item(
            run_id=run.id,
            source_id=source.id,
            url="https://filter.example/product/1",
            name="Лента для фильтра",
            emails=[],
            phones=[],
            characteristics={},
            keywords=[],
            score=5.0,
        )
        session.add(item)
        await session.commit()
        company_id = company.id
        item_id = item.id

    draft = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={"title": "Альфа черновик", "subject": "Тема А", "action": "draft"},
    )
    assert draft.status_code == 201
    sent = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Бета лента",
            "subject": "Лента",
            "emails": ["klavrenuk@yandex.ru"],
            "item_ids": [item_id],
            "action": "send",
        },
    )
    assert sent.status_code == 201
    company_mailing = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Гамма трубы",
            "subject": "Трубы",
            "emails": ["klavrenuk@yandex.ru"],
            "company_ids": [company_id],
            "action": "send",
        },
    )
    assert company_mailing.status_code == 201
    draft_id = draft.json()["id"]
    sent_id = sent.json()["id"]
    company_mailing_id = company_mailing.json()["id"]
    assert await run_mailing_jobs(env) == 2

    searched = await env.client.get(
        f"{API}/mailings", headers=headers, params={"q": "АЛЬФА"}
    )
    assert searched.status_code == 200
    assert searched.json()["total"] == 1
    assert searched.json()["items"][0]["id"] == draft_id

    by_status = await env.client.get(
        f"{API}/mailings", headers=headers, params={"status": "completed"}
    )
    assert by_status.status_code == 200
    assert {item["id"] for item in by_status.json()["items"]} == {
        sent_id,
        company_mailing_id,
    }

    by_company_content = await env.client.get(
        f"{API}/mailings", headers=headers, params={"content": "companies"}
    )
    assert by_company_content.status_code == 200
    assert [item["id"] for item in by_company_content.json()["items"]] == [company_mailing_id]

    by_product_content = await env.client.get(
        f"{API}/mailings", headers=headers, params={"content": "products"}
    )
    assert by_product_content.status_code == 200
    assert [item["id"] for item in by_product_content.json()["items"]] == [sent_id]

    by_both_content = await env.client.get(
        f"{API}/mailings", headers=headers, params={"content": "both"}
    )
    assert by_both_content.status_code == 200
    assert by_both_content.json()["total"] == 0

    by_title_asc = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"sort_by": "title", "sort_order": "asc"},
    )
    assert by_title_asc.status_code == 200
    assert [item["title"] for item in by_title_asc.json()["items"]] == [
        "Альфа черновик",
        "Бета лента",
        "Гамма трубы",
    ]

    by_id_asc = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"sort_by": "id", "sort_order": "asc"},
    )
    assert [item["id"] for item in by_id_asc.json()["items"]] == [
        draft_id,
        sent_id,
        company_mailing_id,
    ]

    by_created_asc = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"sort_by": "created_at", "sort_order": "asc"},
    )
    assert [item["id"] for item in by_created_asc.json()["items"]] == [
        draft_id,
        sent_id,
        company_mailing_id,
    ]

    future_filter = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"date_from": "2099-01-01"},
    )
    assert future_filter.status_code == 200
    assert future_filter.json()["total"] == 0

    today_filter = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"date_from": "2026-12-25", "date_to": "2099-12-31"},
    )
    assert today_filter.status_code == 200
    assert today_filter.json()["total"] == 3

    by_author = await env.client.get(
        f"{API}/mailings",
        headers=headers,
        params={"sort_by": "created_by", "sort_order": "asc"},
    )
    assert by_author.status_code == 200
    assert by_author.json()["total"] == 3

    invalid_sort = await env.client.get(
        f"{API}/mailings", headers=headers, params={"sort_by": "password"}
    )
    assert invalid_sort.status_code == 422


async def test_mailing_preview_html(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)
    attachment = await env.client.post(
        f"{API}/mailings/attachments",
        headers=headers,
        json={
            "filename": "offer.pdf",
            "content_type": "application/pdf",
            "data_base64": base64.b64encode(b"%PDF-1.4 preview").decode("ascii"),
        },
    )
    assert attachment.status_code == 201

    created = await env.client.post(
        f"{API}/mailings",
        headers=headers,
        json={
            "title": "Превью",
            "subject": "Заголовок <тест>",
            "body": (
                "<p><strong>Привет</strong></p>"
                "<img src='https://example.ru/photo.png' alt='Фото'>"
                "<script>alert(1)</script>"
            ),
            "emails": ["klavrenuk@yandex.ru"],
            "attachment_ids": [attachment.json()["id"]],
            "action": "draft",
        },
    )
    assert created.status_code == 201, created.text
    mailing_id = created.json()["id"]

    assert (await env.client.get(f"{API}/mailings/{mailing_id}/preview")).status_code == 401

    preview = await env.client.get(
        f"{API}/mailings/{mailing_id}/preview", headers=headers
    )
    assert preview.status_code == 200, preview.text
    html = preview.json()["html"]
    assert "Ступинский Торговый Дом" in html
    assert "Заголовок &lt;тест&gt;" in html
    assert "<strong" in html and "Привет" in html
    assert "https://example.ru/photo.png" in html
    assert "max-width:100%" in html
    assert "Вложения" in html and "offer.pdf" in html
    assert "<script" not in html
    assert not html.endswith("<!--")

    missing = await env.client.get(f"{API}/mailings/99999/preview", headers=headers)
    assert missing.status_code == 404


async def test_mailings_export_xlsx(api_env: ApiEnv) -> None:
    from io import BytesIO

    from openpyxl import load_workbook

    env = api_env
    headers = await auth_headers(env)
    assert (await env.client.get(f"{API}/mailings/export")).status_code == 401

    for title in ("Бета", "Альфа"):
        created = await env.client.post(
            f"{API}/mailings",
            headers=headers,
            json={
                "title": title,
                "subject": f"Тема {title}",
                "emails": ["klavrenuk@yandex.ru"],
                "action": "draft",
            },
        )
        assert created.status_code == 201, created.text

    exported = await env.client.get(
        f"{API}/mailings/export",
        headers=headers,
        params={"format": "xlsx", "sort_by": "title", "sort_order": "asc"},
    )
    assert exported.status_code == 200, exported.text
    assert f'filename="mailings_{date.today():%d_%m_%Y}.xlsx"' in exported.headers[
        "content-disposition"
    ]
    expected_mailings = f"Рассылки_{date.today():%d_%m_%Y}.xlsx"
    assert f"filename*=UTF-8''{quote(expected_mailings)}" in exported.headers[
        "content-disposition"
    ]
    workbook = load_workbook(BytesIO(exported.content))
    rows = list(workbook.active.values)
    assert rows[0][:4] == ("ID", "Название", "Заголовок", "Статус")
    assert [row[1] for row in rows[1:]] == ["Альфа", "Бета"]
    assert rows[1][3] == "Черновик"

    csv_export = await env.client.get(
        f"{API}/mailings/export",
        headers=headers,
        params={"format": "csv", "status": "draft"},
    )
    assert csv_export.status_code == 200
    assert f'filename="mailings_{date.today():%d_%m_%Y}.csv"' in csv_export.headers[
        "content-disposition"
    ]
    csv_text = csv_export.content.decode("utf-8-sig")
    assert "Альфа" in csv_text and "Черновик" in csv_text


async def test_items_sorting_by_all_fields(api_env: ApiEnv) -> None:
    env = api_env
    headers = await auth_headers(env)
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    async with env.db.session_factory() as session:
        source_a = Source(
            key="sort_site_a",
            name="Альфа",
            base_url="https://sort-a.example/",
            start_urls=["https://sort-a.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        source_b = Source(
            key="sort_site_b",
            name="Бета",
            base_url="https://sort-b.example/",
            start_urls=["https://sort-b.example/"],
            mode="http",
            obey_robots=True,
            include_patterns=[],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=True,
        )
        run = CrawlRun(status="completed", trigger="manual", params={})
        industry_a = Industry(name="Авиация", keywords=[])
        industry_b = Industry(name="Стройка", keywords=[])
        session.add_all([source_a, source_b, run, industry_a, industry_b])
        await session.flush()
        item_a = Item(
            run_id=run.id,
            source_id=source_a.id,
            url="https://sort-a.example/1",
            name="Бета",
            article="B-2",
            email="b@example.ru",
            emails=["b@example.ru"],
            phones=[],
            characteristics={},
            keywords=["бета"],
            score=1.0,
            created_at=base_time,
        )
        item_b = Item(
            run_id=run.id,
            source_id=source_b.id,
            url="https://sort-b.example/1",
            name="Альфа",
            article="A-1",
            email="a@example.ru",
            emails=["a@example.ru"],
            phones=[],
            characteristics={},
            keywords=["альфа"],
            score=1.0,
            created_at=base_time + timedelta(days=1),
        )
        item_c = Item(
            run_id=run.id,
            source_id=source_b.id,
            url="https://sort-b.example/2",
            name=None,
            article=None,
            email="c@example.ru",
            emails=["c@example.ru"],
            phones=[],
            characteristics={},
            keywords=["гамма"],
            score=1.0,
            created_at=base_time + timedelta(days=2),
        )
        session.add_all([item_a, item_b, item_c])
        await session.flush()
        session.add_all(
            [
                ItemIndustry(item_id=item_a.id, industry_id=industry_b.id, is_manual=False),
                ItemIndustry(item_id=item_b.id, industry_id=industry_a.id, is_manual=False),
                ItemIndustry(item_id=item_c.id, industry_id=industry_b.id, is_manual=False),
            ]
        )
        await session.commit()
        run_id = run.id
        id_a, id_b, id_c = item_a.id, item_b.id, item_c.id

    expected_asc = {
        "name": [id_b, id_a, id_c],
        "article": [id_b, id_a, id_c],
        "contacts": [id_b, id_a, id_c],
        "source": [id_a, id_b, id_c],
        "keywords": [id_b, id_a, id_c],
        "industries": [id_b, id_a, id_c],
        "created_at": [id_a, id_b, id_c],
    }
    for sort_by, expected in expected_asc.items():
        response = await env.client.get(
            f"{API}/items",
            headers=headers,
            params={"run_id": run_id, "sort_by": sort_by, "sort_order": "asc"},
        )
        assert response.status_code == 200, response.text
        assert [entry["id"] for entry in response.json()["items"]] == expected

    date_desc = await env.client.get(
        f"{API}/runs/{run_id}/items",
        headers=headers,
        params={"sort_by": "created_at", "sort_order": "desc"},
    )
    assert date_desc.status_code == 200
    assert [entry["id"] for entry in date_desc.json()["items"]] == [id_c, id_b, id_a]

    name_desc = await env.client.get(
        f"{API}/items",
        headers=headers,
        params={"run_id": run_id, "sort_by": "name", "sort_order": "desc"},
    )
    assert name_desc.status_code == 200
    assert [entry["id"] for entry in name_desc.json()["items"]] == [id_a, id_b, id_c]

    default_order = await env.client.get(
        f"{API}/items", headers=headers, params={"run_id": run_id}
    )
    assert default_order.status_code == 200
    assert [entry["id"] for entry in default_order.json()["items"]] == [id_c, id_b, id_a]

    invalid_sort = await env.client.get(
        f"{API}/items", headers=headers, params={"sort_by": "password"}
    )
    assert invalid_sort.status_code == 422

    exported = await env.client.get(
        f"{API}/items/export",
        headers=headers,
        params={
            "run_id": run_id,
            "format": "csv",
            "sort_by": "name",
            "sort_order": "asc",
        },
    )
    assert exported.status_code == 200
    lines = exported.content.decode("utf-8-sig").splitlines()
    assert [line.split(",", 1)[0] for line in lines[1:]] == [
        str(id_b),
        str(id_a),
        str(id_c),
    ]

    invalid_export_sort = await env.client.get(
        f"{API}/items/export",
        headers=headers,
        params={"sort_by": "password"},
    )
    assert invalid_export_sort.status_code == 422
