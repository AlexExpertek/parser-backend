from pathlib import Path

import pytest

from app.core.exceptions import ConfigurationError
from app.parser.config import load_sources


def test_load_sources_with_auth(tmp_path: Path) -> None:
    config_file = tmp_path / "sources.yaml"
    config_file.write_text(
        """
sources:
  - key: private
    name: "Private source"
    base_url: "https://private.example.ru/"
    mode: http
    auth:
      type: form
      login_url: "https://private.example.ru/login"
      username_env: PRIVATE_USER
      password_env: PRIVATE_PASSWORD
      username_selector: "input[name=login]"
      password_selector: "input[name=password]"
      submit_selector: "button[type=submit]"
      success_selector: ".account"
      check_url: "https://private.example.ru/catalog"
      check_selector: ".catalog"
      session_ttl_minutes: 120
""",
        encoding="utf-8",
    )
    sources = load_sources(config_file)
    assert len(sources) == 1
    auth = sources[0].auth
    assert auth is not None
    assert auth.login_url == "https://private.example.ru/login"
    assert auth.username_env == "PRIVATE_USER"
    assert auth.session_ttl_minutes == 120


def test_load_sources_invalid_auth(tmp_path: Path) -> None:
    config_file = tmp_path / "sources.yaml"
    config_file.write_text(
        """
sources:
  - key: broken
    name: "Broken"
    base_url: "https://broken.example.ru/"
    auth:
      type: oauth
      login_url: "https://broken.example.ru/login"
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError):
        load_sources(config_file)
