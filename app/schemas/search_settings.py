from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.parser.config import KeywordConfig


class SearchSettingsResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    version: int
    config: KeywordConfig
    comment: str | None = None
    created_by: str | None = None
    created_at: datetime
    is_active: bool


class SearchSettingsSaveRequest(BaseModel):
    config: KeywordConfig
    comment: str | None = Field(default=None, max_length=500)


class SearchSettingsHistoryResponse(BaseModel):
    items: list[SearchSettingsResponse]
    total: int


class SearchSettingsPreviewRequest(BaseModel):
    name: str = Field(default="", max_length=2000)
    description: str = Field(default="", max_length=10_000)
    characteristics: dict[str, Any] = Field(default_factory=dict)
    config: KeywordConfig | None = None


class SearchSettingsPreviewResponse(BaseModel):
    keywords: list[str]
    score: float
    matched: bool
