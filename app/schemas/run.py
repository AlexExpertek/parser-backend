from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.parser.config import KeywordConfig


def _default_providers() -> list[Literal["checko"]]:
    return ["checko"]


class CompanySearchParams(BaseModel):
    providers: list[Literal["checko"]] = Field(default_factory=_default_providers)
    okved_codes: list[str] = Field(min_length=1)
    region: str | None = None
    active_only: bool = True


class RunCreateRequest(BaseModel):
    source_keys: list[str] | None = None
    search_config: KeywordConfig | None = None
    kind: Literal["crawl", "company_search"] = "crawl"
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
