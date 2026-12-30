import pytest
from pydantic import ValidationError

from app.db.models import Source
from app.parser.config import SourceConfig
from app.repositories.sources import source_to_config
from app.schemas.source import SourceCreateRequest


def test_source_payload_normalizes_and_defaults_start_urls() -> None:
    payload = SourceCreateRequest(
        key="  Test_Site  ",
        name="  Тестовый источник  ",
        base_url="  https://example.com/  ",
        include_patterns=[" /catalog/ ", "", "   "],
    )

    assert payload.key == "test_site"
    assert payload.name == "Тестовый источник"
    assert payload.base_url == "https://example.com/"
    assert payload.start_urls == ["https://example.com/"]
    assert payload.include_patterns == ["/catalog/"]
    assert payload.mode == "auto"
    assert payload.enabled is True


def test_source_payload_rejects_invalid_key_and_url() -> None:
    with pytest.raises(ValidationError):
        SourceCreateRequest(key="плохой ключ", name="Тест", base_url="https://example.com/")

    with pytest.raises(ValidationError):
        SourceCreateRequest(key="valid-key", name="Тест", base_url="example.com")


def test_source_payload_validates_auth_and_limits() -> None:
    with pytest.raises(ValidationError):
        SourceCreateRequest(
            key="site",
            name="Сайт",
            base_url="https://example.com/",
            max_pages=0,
        )

    with pytest.raises(ValidationError):
        SourceCreateRequest(
            key="site",
            name="Сайт",
            base_url="https://example.com/",
            auth={"type": "form", "login_url": "https://example.com/login"},
        )

    payload = SourceCreateRequest(
        key="private",
        name="Закрытый сайт",
        base_url="https://example.com/",
        auth={
            "type": "form",
            "login_url": "https://example.com/login",
            "username_env": "PRIVATE_LOGIN",
            "password_env": "PRIVATE_PASSWORD",
            "username_selector": "input[name=login]",
            "password_selector": "input[name=password]",
        },
    )
    assert payload.auth["login_url"] == "https://example.com/login"


def test_source_to_config_restores_typed_auth() -> None:
    source = Source(
        id=10,
        key="private",
        name="Закрытый сайт",
        base_url="https://example.com/",
        start_urls=["https://example.com/catalog/"],
        mode="browser",
        max_pages=50,
        max_depth=2,
        delay_seconds=1.0,
        obey_robots=True,
        include_patterns=["https://example\\.com/"],
        exclude_patterns=[],
        product_link_patterns=["/product/"],
        selectors={"catalog": ".catalog"},
        auth={
            "type": "form",
            "login_url": "https://example.com/login",
            "username_env": "PRIVATE_LOGIN",
            "password_env": "PRIVATE_PASSWORD",
            "username_selector": "input[name=login]",
            "password_selector": "input[name=password]",
        },
        enabled=True,
    )

    config = source_to_config(source)

    assert isinstance(config, SourceConfig)
    assert config.key == "private"
    assert config.mode == "browser"
    assert config.start_urls == ["https://example.com/catalog/"]
    assert config.auth is not None
    assert config.auth.login_url == "https://example.com/login"
