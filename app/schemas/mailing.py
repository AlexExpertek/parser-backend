import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class BitrixRecipientResponse(BaseModel):
    id: int
    bitrix_id: str
    name: str
    email: str
    department: str | None = None


class MailingCreateRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=255)
    subject: str = Field(min_length=1, max_length=500)
    body: str | None = None
    recipient_ids: list[int] = Field(default_factory=list)
    contact_ids: list[int] = Field(default_factory=list)
    emails: list[str] = Field(default_factory=list)
    attachment_ids: list[int] = Field(default_factory=list)
    item_ids: list[int] = Field(default_factory=list)
    company_ids: list[int] = Field(default_factory=list)
    action: Literal["send", "draft"] = "send"

    @field_validator("body")
    @classmethod
    def clean_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @field_validator("recipient_ids", "contact_ids", "attachment_ids", "item_ids", "company_ids")
    @classmethod
    def clean_ids(cls, values: list[int]) -> list[int]:
        result: list[int] = []
        for value in values:
            if value not in result:
                result.append(value)
        return result

    @field_validator("emails")
    @classmethod
    def clean_emails(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()
        for raw in values:
            email = raw.strip().lower()
            if not email:
                continue
            if not _EMAIL_PATTERN.match(email):
                raise ValueError(f"Некорректный e-mail: {raw}")
            if email in seen:
                continue
            seen.add(email)
            result.append(email)
        return result

    @model_validator(mode="after")
    def validate_send(self) -> "MailingCreateRequest":
        if self.action == "send" and not (self.contact_ids or self.emails):
            raise ValueError("Выберите хотя бы одного получателя")
        return self


class MailingAttachmentUploadRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=150)
    data_base64: str = Field(min_length=1)


class MailingAttachmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    content_type: str | None = None
    size: int
    created_at: datetime


class MailingImageUploadRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=150)
    data_base64: str = Field(min_length=1)


class MailingImageResponse(BaseModel):
    id: int
    url: str


class MailingPreviewResponse(BaseModel):
    html: str


class MailingRecipientResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    bitrix_id: str
    name: str
    email: str
    department: str | None = None
    status: str
    error: str | None = None
    sent_at: datetime | None = None


class MailingItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: int | None = None
    position: int
    name: str | None = None
    article: str | None = None
    url: str | None = None
    characteristics: dict[str, Any] = Field(default_factory=dict)


class MailingCompanyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int | None = None
    position: int
    name: str
    inn: str | None = None
    website: str | None = None
    region: str | None = None
    emails: list[str] = Field(default_factory=list)
    phones: list[str] = Field(default_factory=list)


class MailingLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    level: str
    message: str
    created_at: datetime


class MailingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    subject: str
    body: str | None = None
    status: str
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    recipients_count: int = 0
    sent_count: int = 0
    error_count: int = 0
    error_message: str | None = None
    items_count: int = 0
    companies_count: int = 0
    attachments_count: int = 0


class MailingDetailResponse(MailingResponse):
    recipients: list[MailingRecipientResponse] = Field(default_factory=list)
    items: list[MailingItemResponse] = Field(default_factory=list)
    companies: list[MailingCompanyResponse] = Field(default_factory=list)
    attachments: list[MailingAttachmentResponse] = Field(default_factory=list)
    logs: list[MailingLogResponse] = Field(default_factory=list)


class MailingListResponse(BaseModel):
    items: list[MailingResponse]
    total: int
    limit: int
    offset: int
