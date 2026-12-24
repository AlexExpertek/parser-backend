from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_arq_pool, get_redis
from app.core.config import Settings, get_settings
from app.db.models import Company, CrawlRun, Page
from app.db.session import get_session
from app.main import create_app
from app.services.checko import CheckoClient

pytestmark = pytest.mark.integration

API = "/api/v1"


@dataclass(slots=True)
class ApiEnv:
    client: httpx.AsyncClient
    db: Any
    redis: Any
    arq_pool: Any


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
