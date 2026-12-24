from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CompanyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    inn: str | None = None
    ogrn: str | None = None
    name: str
    full_name: str | None = None
    status: str | None = None
    okved_main: str | None = None
    okved_codes: list[str] = Field(default_factory=list)
    region: str | None = None
    region_code: str | None = None
    city: str | None = None
    address: str | None = None
    website: str | None = None
    website_domain: str | None = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    origins: list[dict[str, Any]] = Field(default_factory=list)
    source_id: int | None = None
    created_at: datetime
    updated_at: datetime


class CompanyListResponse(BaseModel):
    items: list[CompanyResponse]
    total: int
    limit: int
    offset: int
