from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class IndustryPayload(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=255)
    parent_id: int | None = None
    description: str | None = None
    keywords: list[str] = Field(default_factory=list)

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("keywords", mode="before")
    @classmethod
    def clean_keywords(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("Ключевые слова должны быть списком строк")
        result: list[str] = []
        seen: set[str] = set()
        for raw in value:
            if not isinstance(raw, str):
                raise ValueError("Ключевые слова должны быть строками")
            keyword = raw.strip()
            if not keyword:
                continue
            normalized = keyword.casefold()
            if normalized in seen:
                continue
            seen.add(normalized)
            result.append(keyword)
        return result


class IndustryCreateRequest(IndustryPayload):
    pass


class IndustryUpdateRequest(IndustryPayload):
    pass


class IndustryBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class IndustryResponse(BaseModel):
    id: int
    parent_id: int | None = None
    name: str
    description: str | None = None
    keywords: list[str] = Field(default_factory=list)
    items_count: int = 0
    children: list["IndustryResponse"] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


IndustryResponse.model_rebuild()
