from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.parser.config import KeywordConfig


class RunCreateRequest(BaseModel):
    source_keys: list[str] | None = None
    search_config: KeywordConfig | None = None


class RunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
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
