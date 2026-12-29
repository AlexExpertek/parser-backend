from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.parser.config import SourceAuthConfig


class SourcePayload(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    key: str | None = Field(default=None, min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=255)
    base_url: str = Field(min_length=1)
    start_urls: list[str] = Field(default_factory=list)
    mode: Literal["http", "browser", "auto"] = "auto"
    max_pages: int | None = Field(default=None, ge=1, le=100000)
    max_depth: int | None = Field(default=None, ge=0, le=50)
    delay_seconds: float | None = Field(default=None, ge=0, le=3600)
    obey_robots: bool = True
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    product_link_patterns: list[str] = Field(default_factory=list)
    selectors: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("key", mode="before")
    @classmethod
    def normalize_key(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        normalized = value.strip().lower()
        if not normalized:
            return None
        if len(normalized) > 100 or not all(
            char.isascii() and (char.islower() or char.isdigit() or char in "-_")
            for char in normalized
        ):
            raise ValueError(
                "Ключ может содержать только латинские буквы в нижнем регистре, "
                "цифры, дефис и подчёркивание"
            )
        return normalized

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("Базовый URL должен начинаться с http:// или https://")
        return value

    @field_validator("start_urls")
    @classmethod
    def validate_start_urls(cls, values: list[str]) -> list[str]:
        urls = [value.strip() for value in values if value and value.strip()]
        for url in urls:
            if not url.startswith(("http://", "https://")):
                raise ValueError("Стартовый URL должен начинаться с http:// или https://")
        return urls

    @field_validator("include_patterns", "exclude_patterns", "product_link_patterns")
    @classmethod
    def clean_patterns(cls, values: list[str]) -> list[str]:
        return [value.strip() for value in values if value and value.strip()]

    @field_validator("auth")
    @classmethod
    def validate_auth(cls, value: dict[str, Any]) -> dict[str, Any]:
        if not value:
            return {}
        validated = SourceAuthConfig.model_validate(value)
        return validated.model_dump(mode="json", exclude_none=True)

    @model_validator(mode="after")
    def ensure_start_urls(self) -> "SourcePayload":
        if not self.start_urls:
            self.start_urls = [self.base_url]
        return self


class SourceCreateRequest(SourcePayload):
    pass


class SourceUpdateRequest(SourcePayload):
    pass


class SourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    key: str
    name: str
    base_url: str
    start_urls: list[str] = Field(default_factory=list)
    mode: str
    max_pages: int | None = None
    max_depth: int | None = None
    delay_seconds: float | None = None
    obey_robots: bool = True
    include_patterns: list[str] = Field(default_factory=list)
    exclude_patterns: list[str] = Field(default_factory=list)
    product_link_patterns: list[str] = Field(default_factory=list)
    selectors: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    enabled: bool
    created_at: datetime
    updated_at: datetime
