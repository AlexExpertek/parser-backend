from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class SourceAuthConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: Literal["form"] = "form"
    login_url: str
    username_env: str
    password_env: str
    username_selector: str
    password_selector: str
    submit_selector: str | None = None
    success_selector: str | None = None
    success_url_contains: str | None = None
    check_url: str | None = None
    check_selector: str | None = None
    session_ttl_minutes: int | None = None


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    name: str
    base_url: str
    start_urls: list[str] = Field(default_factory=list)
    mode: Literal["http", "browser", "auto"] = "auto"
    max_pages: int | None = None
    max_depth: int | None = None
    delay_seconds: float | None = None
    obey_robots: bool = True
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    product_link_patterns: list[str] = Field(default_factory=list)
    selectors: dict[str, Any] = Field(default_factory=dict)
    auth: SourceAuthConfig | None = None
    enabled: bool = True


class WeightedTerm(BaseModel):
    model_config = ConfigDict(extra="ignore")

    term: str = Field(min_length=1, max_length=300)
    weight: float = Field(default=5.0, gt=0, le=1000)


class KeywordConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    terms: list[str] = Field(default_factory=list)
    stop_words: list[str] = Field(default_factory=list)
    priority_phrases: list[WeightedTerm] = Field(default_factory=list)
    material_terms: list[str] = Field(default_factory=list)
    product_terms: list[str] = Field(default_factory=list)
    material_product_weight: float = Field(default=4.0, ge=0, le=1000)
    boost_terms: list[str] = Field(default_factory=list)
    boost_weight: float = Field(default=1.0, ge=0, le=1000)

    @model_validator(mode="after")
    def _validate_search_rules(self) -> "KeywordConfig":
        has_phrases = bool([item for item in self.priority_phrases if item.term.strip()])
        has_combo = bool(
            [term for term in self.material_terms if term.strip()]
            and [term for term in self.product_terms if term.strip()]
        )
        has_terms = bool([term for term in self.terms if term.strip()])
        if not (has_phrases or has_combo or has_terms):
            raise ValueError(
                "Search config must define priority_phrases, "
                "material+product terms, or legacy terms"
            )
        return self


def _resolve_path(path: Path) -> Path:
    if path.is_absolute():
        return path
    if path.exists():
        return path
    candidate = PROJECT_ROOT / path
    if candidate.exists():
        return candidate
    return path


def _load_yaml(path: Path) -> Any:
    resolved = _resolve_path(path)
    if not resolved.exists():
        raise ConfigurationError(f"Config file not found: {resolved}")
    with resolved.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_sources(path: Path) -> list[SourceConfig]:
    data = _load_yaml(path)
    raw_sources = data.get("sources") or []
    if not isinstance(raw_sources, list):
        raise ConfigurationError("sources.yaml: 'sources' must be a list")

    result: list[SourceConfig] = []
    for entry in raw_sources:
        try:
            config = SourceConfig.model_validate(entry)
        except ValidationError as exc:
            raise ConfigurationError(f"Invalid source config: {exc}") from exc
        if not config.start_urls:
            config.start_urls = [config.base_url]
        result.append(config)
    return result


def load_keywords(path: Path) -> KeywordConfig:
    data = _load_yaml(path)
    try:
        return KeywordConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigurationError(f"Invalid keywords config: {exc}") from exc
