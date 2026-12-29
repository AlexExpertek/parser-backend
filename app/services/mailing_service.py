import base64
import binascii
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import (
    Company,
    Item,
    Mailing,
    MailingAttachment,
    MailingCompany,
    MailingImage,
    MailingItem,
    MailingLog,
    MailingRecipient,
)
from app.repositories.contacts import ContactRepository
from app.repositories.mailings import MailingsRepository
from app.schemas.mailing import (
    MailingAttachmentUploadRequest,
    MailingCreateRequest,
    MailingImageUploadRequest,
)
from app.services.bitrix24 import (
    BITRIX_FROM_EMAIL,
    BITRIX_TO_EMAIL,
    BITRIX_TO_NAME,
    BitrixError,
    list_bitrix_recipients,
    send_email,
)
from app.services.email_template import render_email_html

MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024
MAX_ATTACHMENTS = 10
MAX_IMAGE_SIZE = 5 * 1024 * 1024


def _decode_base64_file(data_base64: str) -> bytes:
    data_text = data_base64.strip()
    if data_text.startswith("data:") and "," in data_text:
        data_text = data_text.split(",", 1)[1]
    data_text = "".join(data_text.split())
    try:
        return base64.b64decode(data_text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MailingValidationError("Некорректные данные файла") from exc


def _detect_image_content_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


class MailingNotFoundError(LookupError):
    pass


class MailingConflictError(ValueError):
    pass


class MailingValidationError(ValueError):
    pass


class MailingDeliveryError(RuntimeError):
    pass


class MailingService:
    def __init__(self, session: AsyncSession, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.repo = MailingsRepository(session)

    @staticmethod
    def list_bitrix_recipients() -> list[dict[str, Any]]:
        return list_bitrix_recipients()

    async def list_mailings(
        self,
        *,
        limit: int = 20,
        offset: int = 0,
        q: str | None = None,
        status: str | None = None,
        content: str | None = None,
        created_by: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[Mailing], int]:
        return await self.repo.list_mailings(
            limit=limit,
            offset=offset,
            q=q,
            status=status,
            content=content,
            created_by=created_by,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            sort_order=sort_order,
        )

    async def get(self, mailing_id: int) -> Mailing:
        mailing = await self.repo.get(mailing_id, with_details=True)
        if mailing is None:
            raise MailingNotFoundError("Рассылка не найдена")
        return mailing

    async def upload_attachment(
        self, payload: MailingAttachmentUploadRequest
    ) -> MailingAttachment:
        filename = payload.filename.replace("\\", "/").split("/")[-1].strip()
        if not filename:
            raise MailingValidationError("Некорректное имя файла")
        data = _decode_base64_file(payload.data_base64)
        if not data:
            raise MailingValidationError("Файл пустой")
        if len(data) > MAX_ATTACHMENT_SIZE:
            raise MailingValidationError("Размер файла превышает 10 МБ")
        content_type = payload.content_type.strip() if payload.content_type else None
        await self.session.execute(
            delete(MailingAttachment).where(
                MailingAttachment.mailing_id.is_(None),
                MailingAttachment.created_at < datetime.now(UTC) - timedelta(days=1),
            )
        )
        attachment = MailingAttachment(
            mailing_id=None,
            filename=filename[:255],
            content_type=content_type[:150] if content_type else None,
            size=len(data),
            data=data,
        )
        self.session.add(attachment)
        await self.repo.commit()
        await self.session.refresh(attachment)
        return attachment

    async def upload_image(self, payload: MailingImageUploadRequest) -> MailingImage:
        filename = payload.filename.replace("\\", "/").split("/")[-1].strip()
        if not filename:
            raise MailingValidationError("Некорректное имя файла")
        data = _decode_base64_file(payload.data_base64)
        if not data:
            raise MailingValidationError("Файл пустой")
        if len(data) > MAX_IMAGE_SIZE:
            raise MailingValidationError("Размер изображения превышает 5 МБ")
        content_type = _detect_image_content_type(data)
        if content_type is None:
            raise MailingValidationError(
                "Формат изображения не поддерживается (PNG, JPG, GIF, WEBP)"
            )
        await self.session.execute(
            delete(MailingImage).where(
                MailingImage.created_at < datetime.now(UTC) - timedelta(days=1),
                ~exists().where(func.strpos(Mailing.body, MailingImage.token) > 0),
            )
        )
        image = MailingImage(
            token=secrets.token_urlsafe(24),
            filename=filename[:255],
            content_type=content_type,
            size=len(data),
            data=data,
        )
        self.session.add(image)
        await self.repo.commit()
        await self.session.refresh(image)
        return image

    async def get_image(self, token: str) -> MailingImage | None:
        result = await self.session.execute(
            select(MailingImage).where(MailingImage.token == token)
        )
        return result.scalar_one_or_none()

    async def delete_orphan_attachment(self, attachment_id: int) -> None:
        attachment = await self.session.get(MailingAttachment, attachment_id)
        if attachment is None:
            raise MailingNotFoundError("Вложение не найдено")
        if attachment.mailing_id is not None:
            raise MailingConflictError("Вложение уже привязано к рассылке")
        await self.session.delete(attachment)
        await self.repo.commit()

    async def create(self, payload: MailingCreateRequest, username: str) -> Mailing:
        recipients_rows = await self._build_recipients(payload.contact_ids, payload.emails)
        if payload.action == "send" and not recipients_rows:
            raise MailingValidationError("Выберите хотя бы одного получателя")
        attachments_rows = await self._build_attachments(payload.attachment_ids, None)
        items_rows = await self._build_items(payload.item_ids)
        company_rows = await self._build_companies(payload.company_ids)
        mailing = Mailing(
            title=payload.title,
            subject=payload.subject,
            body=payload.body,
            status="draft",
            created_by=username,
            recipients_count=len(recipients_rows),
            sent_count=0,
            error_count=0,
            recipients=recipients_rows,
            items=items_rows,
            companies=company_rows,
            attachments=attachments_rows,
        )
        mailing.logs.append(
            MailingLog(
                level="info",
                message=(
                    "Черновик рассылки создан"
                    if payload.action == "draft"
                    else "Рассылка создана"
                ),
            )
        )
        self.session.add(mailing)
        if payload.action == "send":
            await self._deliver(mailing)
        await self.repo.commit()
        if mailing.status == "failed":
            raise MailingDeliveryError(
                mailing.error_message or "Не удалось отправить письмо через Битрикс24"
            )
        created = await self.repo.get(mailing.id, with_details=True)
        if created is None:
            raise MailingNotFoundError("Рассылка не найдена")
        return created

    async def update(
        self,
        mailing_id: int,
        payload: MailingCreateRequest,
        username: str,
    ) -> Mailing:
        mailing = await self.get(mailing_id)
        if mailing.status != "draft":
            raise MailingConflictError(
                "Редактировать и отправлять можно только черновик рассылки"
            )
        recipients_rows = await self._build_recipients(payload.contact_ids, payload.emails)
        if payload.action == "send" and not recipients_rows:
            raise MailingValidationError("Выберите хотя бы одного получателя")
        attachments_rows = await self._build_attachments(payload.attachment_ids, mailing.id)
        items_rows = await self._build_items(payload.item_ids)
        company_rows = await self._build_companies(payload.company_ids)
        mailing.title = payload.title
        mailing.subject = payload.subject
        mailing.body = payload.body
        mailing.created_by = mailing.created_by or username
        mailing.recipients.clear()
        mailing.recipients.extend(recipients_rows)
        mailing.items.clear()
        mailing.items.extend(items_rows)
        mailing.companies.clear()
        mailing.companies.extend(company_rows)
        mailing.attachments = attachments_rows
        mailing.recipients_count = len(recipients_rows)
        mailing.sent_count = 0
        mailing.error_count = 0
        mailing.error_message = None
        if payload.action == "draft":
            mailing.logs.append(MailingLog(level="info", message="Черновик обновлён"))
            await self.repo.commit()
        else:
            mailing.logs.append(MailingLog(level="info", message="Черновик отправлен"))
            await self._deliver(mailing)
            failed = mailing.status == "failed"
            error_message = mailing.error_message
            if failed:
                mailing.status = "draft"
            await self.repo.commit()
            if failed:
                raise MailingDeliveryError(
                    error_message or "Не удалось отправить письмо через Битрикс24"
                )
        updated = await self.repo.get(mailing_id, with_details=True)
        if updated is None:
            raise MailingNotFoundError("Рассылка не найдена")
        return updated

    async def delete(self, mailing_id: int) -> None:
        mailing = await self.get(mailing_id)
        if mailing.status != "draft":
            raise MailingConflictError("Удалить можно только черновик рассылки")
        await self.session.delete(mailing)
        await self.repo.commit()

    async def _build_recipients(
        self, contact_ids: list[int], emails: list[str]
    ) -> list[MailingRecipient]:
        rows: list[MailingRecipient] = []
        seen_emails: set[str] = set()
        if contact_ids:
            contacts = await ContactRepository(self.session).get_by_ids(contact_ids)
            by_id = {int(contact.id): contact for contact in contacts}
            missing = [value for value in contact_ids if value not in by_id]
            if missing:
                raise MailingValidationError(
                    "Контакты не найдены: " + ", ".join(str(value) for value in missing)
                )
            for contact_id in contact_ids:
                contact = by_id[contact_id]
                email = (contact.email or "").strip()
                if not email:
                    raise MailingValidationError(f"У контакта #{contact_id} нет e-mail")
                email_key = email.lower()
                if email_key in seen_emails:
                    continue
                seen_emails.add(email_key)
                rows.append(
                    MailingRecipient(
                        bitrix_id=f"contact:{contact.id}",
                        name=(
                            contact.company_name
                            or contact.context_name
                            or email
                        )[:255],
                        email=email,
                        department=None,
                        status="pending",
                    )
                )
        for raw_email in emails:
            email = raw_email.strip()
            email_key = email.lower()
            if not email or email_key in seen_emails:
                continue
            seen_emails.add(email_key)
            is_hardcoded = email_key == BITRIX_TO_EMAIL.lower()
            rows.append(
                MailingRecipient(
                    bitrix_id="hardcoded" if is_hardcoded else "manual",
                    name=BITRIX_TO_NAME if is_hardcoded else email.split("@")[0],
                    email=email,
                    department=None,
                    status="pending",
                )
            )
        return rows

    async def _build_attachments(
        self, attachment_ids: list[int], mailing_id: int | None
    ) -> list[MailingAttachment]:
        if not attachment_ids:
            return []
        if len(attachment_ids) > MAX_ATTACHMENTS:
            raise MailingValidationError(
                f"Можно прикрепить не более {MAX_ATTACHMENTS} файлов"
            )
        attachments = await self.repo.get_attachments_by_ids(attachment_ids)
        by_id = {int(attachment.id): attachment for attachment in attachments}
        missing = [value for value in attachment_ids if value not in by_id]
        if missing:
            raise MailingValidationError(
                "Вложения не найдены: " + ", ".join(str(value) for value in missing)
            )
        rows: list[MailingAttachment] = []
        for attachment_id in attachment_ids:
            attachment = by_id[attachment_id]
            if attachment.mailing_id is not None and attachment.mailing_id != mailing_id:
                raise MailingValidationError(
                    f"Вложение #{attachment_id} уже привязано к другой рассылке"
                )
            rows.append(attachment)
        return rows

    async def _build_items(self, item_ids: list[int]) -> list[MailingItem]:
        if not item_ids:
            return []
        items = await self.repo.get_items_by_ids(item_ids)
        by_id: dict[int, Item] = {int(item.id): item for item in items}
        missing = [value for value in item_ids if value not in by_id]
        if missing:
            raise MailingValidationError(
                "Товары не найдены: " + ", ".join(str(value) for value in missing)
            )
        rows: list[MailingItem] = []
        for position, item_id in enumerate(item_ids):
            item = by_id[item_id]
            rows.append(
                MailingItem(
                    item_id=item.id,
                    position=position,
                    name=item.name,
                    article=item.article,
                    url=item.url,
                    characteristics=dict(item.characteristics or {}),
                )
            )
        return rows

    async def _build_companies(self, company_ids: list[int]) -> list[MailingCompany]:
        if not company_ids:
            return []
        companies = await self.repo.get_companies_by_ids(company_ids)
        by_id: dict[int, Company] = {int(company.id): company for company in companies}
        missing = [value for value in company_ids if value not in by_id]
        if missing:
            raise MailingValidationError(
                "Компании не найдены: " + ", ".join(str(value) for value in missing)
            )
        rows: list[MailingCompany] = []
        for position, company_id in enumerate(company_ids):
            company = by_id[company_id]
            rows.append(
                MailingCompany(
                    company_id=company.id,
                    position=position,
                    name=company.name,
                    inn=company.inn,
                    website=company.website,
                    region=company.region,
                    emails=list(company.emails or []),
                    phones=list(company.phones or []),
                )
            )
        return rows

    async def _deliver(self, mailing: Mailing) -> None:
        mailing.started_at = datetime.now(UTC)
        body_html = self._build_body_html(mailing)
        attachments_payload = [
            {
                "filename": attachment.filename,
                "data_base64": base64.b64encode(attachment.data).decode("ascii"),
            }
            for attachment in mailing.attachments
        ]
        sent_count = 0
        error_count = 0
        errors: list[str] = []
        sent_emails: list[str] = []
        for recipient in mailing.recipients:
            try:
                await send_email(
                    self.settings,
                    to_email=recipient.email,
                    to_name=recipient.name,
                    subject=mailing.subject,
                    body_html=body_html,
                    attachments=attachments_payload,
                )
            except BitrixError as exc:
                error_text = str(exc)
                recipient.status = "failed"
                recipient.error = error_text
                recipient.sent_at = None
                error_count += 1
                errors.append(f"{recipient.email}: {error_text}")
                mailing.logs.append(
                    MailingLog(
                        level="error",
                        message=(
                            f"Ошибка отправки через Битрикс24 на "
                            f"{recipient.email}: {error_text}"
                        ),
                    )
                )
            else:
                recipient.status = "sent"
                recipient.error = None
                recipient.sent_at = datetime.now(UTC)
                sent_count += 1
                sent_emails.append(recipient.email)
        finished = datetime.now(UTC)
        mailing.finished_at = finished
        mailing.sent_count = sent_count
        mailing.error_count = error_count
        mailing.error_message = "; ".join(errors) if errors else None
        if sent_count == 0:
            mailing.status = "failed"
            mailing.logs.append(
                MailingLog(
                    level="error",
                    message="Письма не отправлены через Битрикс24",
                )
            )
            return
        mailing.status = "completed"
        mailing.logs.append(
            MailingLog(
                level="info",
                message=(
                    f"Письмо отправлено через Битрикс24 на {', '.join(sent_emails)} "
                    f"(отправитель {BITRIX_FROM_EMAIL})"
                ),
            )
        )

    @staticmethod
    def _build_body_html(mailing: Mailing) -> str:
        return render_email_html(
            subject=mailing.subject,
            body=mailing.body,
            attachments=[(item.filename, item.size) for item in mailing.attachments],
        )

    def build_preview_html(self, mailing: Mailing) -> str:
        return self._build_body_html(mailing).removesuffix("<!--")
