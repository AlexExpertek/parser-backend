from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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
