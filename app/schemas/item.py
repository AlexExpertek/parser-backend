from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.industry import IndustryBrief

ItemSortField = Literal[
    "name",
    "article",
    "contacts",
    "source",
    "keywords",
    "industries",
    "created_at",
    "id",
]


class ItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    source_id: int
    page_id: int | None = None
    url: str
    name: str | None = None
    article: str | None = None
    email: str | None = None
    phone: str | None = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)
    description: str | None = None
    characteristics: dict[str, Any] = Field(default_factory=dict)
    keywords: list[str] = Field(default_factory=list)
    score: float = 0.0
    industries: list[IndustryBrief] = Field(default_factory=list)
    created_at: datetime


class ItemListResponse(BaseModel):
    items: list[ItemResponse]
    total: int
    limit: int
    offset: int


class ItemIndustriesUpdateRequest(BaseModel):
    industry_ids: list[int] = Field(default_factory=list)
