from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any, cast
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select

from app.db.enums import RunStatus
from app.db.models import (
    Contact,
    ContactIndustry,
    CrawlRun,
    Industry,
    Item,
    Page,
    RunLog,
    Source,
)
from app.parser.config import KeywordConfig, WeightedTerm
from app.repositories.search_settings import SearchSettingsRepository
from app.services.pipeline_service import PipelineService

pytestmark = pytest.mark.integration


@dataclass(slots=True)
class FixtureSite:
    base_url: str
    requests: list[str]


class _FixtureServer(ThreadingHTTPServer):
    routes: dict[str, tuple[int, str, str]]
    requests: list[str]


class _FixtureHandler(BaseHTTPRequestHandler):
    server: _FixtureServer

    def do_GET(self) -> None:  # noqa: N802
        server = cast(_FixtureServer, self.server)
        path = urlsplit(self.path).path
        server.requests.append(path)
        route = server.routes.get(path)
        if route is None:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"not found")
            return
        status, content_type, body = route
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        return None


def _product_html() -> str:
    return """<!doctype html>
<html lang="ru">
<head>
  <title>Тестовая лента</title>
  <meta name="description" content="Лента для интеграционного теста">
</head>
<body>
  <h1>Тестовая лента</h1>
  <span itemprop="sku">ART-123</span>
  <p>Тестовая лента из алюминиевого сплава для проверки парсера.</p>
  <table>
    <tr><th>Материал</th><td>алюминий</td></tr>
  </table>
  <a href="mailto:sales@example.ru">sales@example.ru</a>
  <a href="tel:+74951234567">+7 (495) 123-45-67</a>
</body>
</html>"""


def _routes(base_url: str) -> dict[str, tuple[int, str, str]]:
    catalog = f"""<!doctype html>
<html lang="ru">
<head><title>Каталог</title></head>
<body>
  <h1>Каталог</h1>
  <a href="{base_url}/product/one">Товар 1</a>
  <a href="{base_url}/product/two">Дубль</a>
  <a href="{base_url}/other/">Другое</a>
  <a href="{base_url}/private/secret">Закрытая страница</a>
  <a href="{base_url}/excluded/page">Исключённая страница</a>
  <a href="{base_url}/files/doc.pdf">PDF</a>
  <a href="https://external.example/page">Внешняя ссылка</a>
</body>
</html>"""
    return {
        "/robots.txt": (200, "text/plain; charset=utf-8", "User-agent: *\nDisallow: /private/\n"),
        "/catalog/": (200, "text/html; charset=utf-8", catalog),
        "/product/one": (200, "text/html; charset=utf-8", _product_html()),
        "/product/two": (200, "text/html; charset=utf-8", _product_html()),
        "/other/": (
            200,
            "text/html; charset=utf-8",
            "<html><body><h1>Другая продукция</h1><p>Не подходит по словарю.</p></body></html>",
        ),
        "/private/secret": (200, "text/html; charset=utf-8", "<html><body>secret</body></html>"),
        "/excluded/page": (200, "text/html; charset=utf-8", "<html><body>excluded</body></html>"),
        "/files/doc.pdf": (200, "application/pdf", "pdf"),
    }


@pytest.fixture
def fixture_site() -> Iterator[FixtureSite]:
    server = _FixtureServer(("127.0.0.1", 0), _FixtureHandler)
    base_url = f"http://127.0.0.1:{server.server_port}"
    server.requests = []
    server.routes = _routes(base_url)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield FixtureSite(base_url=base_url, requests=server.requests)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


async def test_pipeline_crawls_db_source_with_search_snapshot(
    test_db: Any,
    fake_redis: Any,
    fixture_site: FixtureSite,
) -> None:
    base_url = fixture_site.base_url
    snapshot = KeywordConfig(
        priority_phrases=[WeightedTerm(term="тестовая лента", weight=10.0)]
    )
    active_config = KeywordConfig(
        priority_phrases=[WeightedTerm(term="совсем другое", weight=5.0)]
    )

    async with test_db.session_factory() as session:
        await SearchSettingsRepository(session).create_version(
            config=active_config.model_dump(mode="json"),
            comment="active not matching",
            created_by="test",
        )
        source = Source(
            key="fixture",
            name="Локальный стенд",
            base_url=base_url,
            start_urls=[f"{base_url}/catalog/"],
            mode="http",
            max_pages=10,
            max_depth=2,
            delay_seconds=0.0,
            obey_robots=True,
            include_patterns=[f"^{base_url}/"],
            exclude_patterns=["/excluded/"],
            product_link_patterns=["/product/"],
            selectors={},
            auth={},
            enabled=True,
        )
        disabled_source = Source(
            key="disabled_source",
            name="Выключенный",
            base_url=base_url,
            start_urls=[f"{base_url}/catalog/"],
            mode="http",
            max_pages=10,
            max_depth=2,
            delay_seconds=0.0,
            obey_robots=True,
            include_patterns=[f"^{base_url}/"],
            exclude_patterns=[],
            product_link_patterns=[],
            selectors={},
            auth={},
            enabled=False,
        )
        run = CrawlRun(
            status="queued",
            trigger="manual",
            params={"search_config": snapshot.model_dump(mode="json")},
        )
        industry = Industry(name="Металлургия", keywords=["лента"])
        session.add_all([source, disabled_source, run, industry])
        await session.commit()
        run_id = run.id
        source_id = source.id
        disabled_source_id = disabled_source.id
        industry_id = industry.id

    pipeline = PipelineService(run_id, test_db.session_factory, fake_redis, test_db.settings)
    await pipeline.run()

    async with test_db.session_factory() as session:
        run = await session.get(CrawlRun, run_id)
        assert run is not None
        assert run.status == RunStatus.COMPLETED.value
        assert run.error_message is None
        assert run.pages_processed == 4
        assert run.items_found == 1
        assert run.errors_count == 0

        pages = list((await session.scalars(select(Page).where(Page.run_id == run_id))).all())
        items = list((await session.scalars(select(Item).where(Item.run_id == run_id))).all())
        contacts = list(
            (await session.scalars(select(Contact).where(Contact.run_id == run_id))).all()
        )
        contact_links = list(
            (
                await session.scalars(
                    select(ContactIndustry).where(
                        ContactIndustry.contact_id.in_([contact.id for contact in contacts])
                    )
                )
            ).all()
        )
        logs = list((await session.scalars(select(RunLog).where(RunLog.run_id == run_id))).all())

    assert {page.url for page in pages} == {
        f"{base_url}/catalog/",
        f"{base_url}/product/one",
        f"{base_url}/product/two",
        f"{base_url}/other/",
    }
    assert {page.source_id for page in pages} == {source_id}
    assert disabled_source_id not in {page.source_id for page in pages}
    relevant_pages = [page for page in pages if page.is_relevant]
    assert len(relevant_pages) == 1

    assert len(items) == 1
    item = items[0]
    assert item.source_id == source_id
    assert item.name == "Тестовая лента"
    assert item.article == "ART-123"
    assert item.characteristics.get("Материал") == "алюминий"
    assert "sales@example.ru" in item.emails
    assert item.phones
    assert "495" in item.phones[0]
    assert item.keywords
    assert any("тестовая" in keyword.lower() for keyword in item.keywords)
    assert item.score > 0
    assert item.description and "алюминиевого сплава" in item.description
    assert [entry.id for entry in item.industries] == [industry_id]

    assert len(contacts) == 2
    assert all(contact.source_type == "product" for contact in contacts)
    assert all(contact.run_id == run_id for contact in contacts)
    assert all(contact.context_name == "Тестовая лента" for contact in contacts)
    email_contact = next(contact for contact in contacts if contact.email)
    assert email_contact.email == "sales@example.ru"
    assert email_contact.phone is None
    assert email_contact.company_id is None
    assert email_contact.source_url == item.url
    phone_contact = next(contact for contact in contacts if contact.phone)
    assert phone_contact.email is None
    assert "495" in phone_contact.phone
    assert {link.contact_id for link in contact_links} == {
        contact.id for contact in contacts
    }
    assert {link.industry_id for link in contact_links} == {industry_id}

    assert any(log.message == "Обход завершён" for log in logs)
    assert all(log.level != "error" for log in logs)

    assert "/robots.txt" in fixture_site.requests
    assert "/private/secret" not in fixture_site.requests
    assert "/excluded/page" not in fixture_site.requests
    assert "/files/doc.pdf" not in fixture_site.requests
    assert fake_redis.published
