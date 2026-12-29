from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.parser.config import KeywordConfig

CompanySearchProvider = Literal["checko", "productcenter", "proizvoditel_rf", "google"]


def _default_providers() -> list[CompanySearchProvider]:
    return ["checko"]


class CompanySearchParams(BaseModel):
    providers: list[CompanySearchProvider] = Field(
        default_factory=_default_providers, min_length=1
    )
    okved_codes: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    active_only: bool = True

    @field_validator("okved_codes", "keywords")
    @classmethod
    def clean_list(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            cleaned = str(value).strip()
            if cleaned and cleaned not in result:
                result.append(cleaned)
        return result

    @field_validator("regions")
    @classmethod
    def clean_regions(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            cleaned = str(value).strip()
            if not cleaned:
                continue
            if len(cleaned) != 2 or not cleaned.isdigit():
                raise ValueError("Код региона должен состоять из двух цифр")
            if cleaned not in result:
                result.append(cleaned)
        return result

    @model_validator(mode="after")
    def validate_search_sources(self) -> "CompanySearchParams":
        if "checko" in self.providers and not self.okved_codes:
            raise ValueError("Для поиска в Checko укажите хотя бы один код ОКВЭД")
        catalog_providers = {"productcenter", "proizvoditel_rf", "google"}
        if catalog_providers.intersection(self.providers) and not self.keywords:
            raise ValueError(
                "Для поиска в ProductCenter/Производитель.рф/Google укажите ключевые слова"
            )
        return self


class RunCreateRequest(BaseModel):
    source_keys: list[str] | None = None
    search_config: KeywordConfig | None = None
    kind: Literal["crawl", "company_search", "full"] = "crawl"
    company_search: CompanySearchParams | None = None

    @model_validator(mode="after")
    def validate_company_search(self) -> "RunCreateRequest":
        if self.kind == "company_search" and self.company_search is None:
            raise ValueError("company_search params are required for company_search task")
        return self


class RunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str = "crawl"
    status: str
    trigger: str
    cancel_requested: bool
    pages_processed: int
    items_found: int
    errors_count: int
    error_message: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RunListResponse(BaseModel):
    items: list[RunResponse]
    total: int
    limit: int
    offset: int


class RunLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    level: str
    message: str
    created_at: datetime


class RunLogListResponse(BaseModel):
    items: list[RunLogResponse]
    total: int
