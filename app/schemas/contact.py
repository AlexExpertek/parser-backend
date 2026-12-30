from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.industry import IndustryBrief


class ContactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int | None = None
    company_id: int | None = None
    company_name: str | None = None
    email: str | None = None
    phone: str | None = None
    source_type: str
    source_url: str | None = None
    context_name: str | None = None
    industries: list[IndustryBrief] = Field(default_factory=list)
    created_at: datetime


class ContactListResponse(BaseModel):
    items: list[ContactResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
