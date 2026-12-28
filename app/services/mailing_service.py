import base64
import binascii
import re
from datetime import UTC, date, datetime
from html import escape
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import (
    Company,
    Item,
    Mailing,
    MailingAttachment,
    MailingCompany,
    MailingItem,
    MailingLog,
    MailingRecipient,
)
from app.repositories.contacts import ContactRepository
from app.repositories.mailings import MailingsRepository
from app.schemas.mailing import MailingAttachmentUploadRequest, MailingCreateRequest
from app.services.bitrix24 import (
    BITRIX_FROM_EMAIL,
    BITRIX_TO_EMAIL,
    BITRIX_TO_NAME,
    BitrixError,
    list_bitrix_recipients,
    send_email,
)

_SCRIPT_TAG_RE = re.compile(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", re.IGNORECASE | re.DOTALL)
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024
MAX_ATTACHMENTS = 10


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
        data_text = payload.data_base64.strip()
        if data_text.startswith("data:") and "," in data_text:
            data_text = data_text.split(",", 1)[1]
        data_text = "".join(data_text.split())
        try:
            data = base64.b64decode(data_text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise MailingValidationError("Некорректные данные файла") from exc
        if not data:
            raise MailingValidationError("Файл пустой")
        if len(data) > MAX_ATTACHMENT_SIZE:
            raise MailingValidationError("Размер файла превышает 10 МБ")
        content_type = payload.content_type.strip() if payload.content_type else None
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
        parts: list[str] = []
        if mailing.body:
            if re.search(r"<[a-zA-Z][^>]*>", mailing.body):
                parts.append(_SCRIPT_TAG_RE.sub("", mailing.body))
            else:
                text = escape(mailing.body).replace("\n", "<br>")
                parts.append(f"<p>{text}</p>")
        if mailing.items:
            item_lines: list[str] = []
            for item in mailing.items:
                title = escape(item.name or f"Товар #{item.item_id}")
                article = f" (арт. {escape(item.article)})" if item.article else ""
                url = (
                    f' — <a href="{escape(item.url, quote=True)}">'
                    f"{escape(item.url)}</a>"
                    if item.url
                    else ""
                )
                chars = ""
                if item.characteristics:
                    chars = "".join(
                        f"<li>{escape(str(key))}: {escape(str(value))}</li>"
                        for key, value in item.characteristics.items()
                    )
                    chars = f"<ul>{chars}</ul>"
                item_lines.append(f"<li>{title}{article}{url}{chars}</li>")
            parts.append("<h3>Товары</h3><ul>" + "".join(item_lines) + "</ul>")
        if mailing.companies:
            company_lines: list[str] = []
            for company in mailing.companies:
                details: list[str] = []
                if company.inn:
                    details.append(f"ИНН {escape(company.inn)}")
                if company.website:
                    details.append(
                        f'<a href="{escape(company.website, quote=True)}">'
                        f"{escape(company.website)}</a>"
                    )
                if company.region:
                    details.append(escape(company.region))
                if company.emails:
                    details.append(escape(", ".join(company.emails)))
                if company.phones:
                    details.append(escape(", ".join(company.phones)))
                suffix = f" — {'; '.join(details)}" if details else ""
                company_lines.append(f"<li>{escape(company.name)}{suffix}</li>")
            parts.append("<h3>Компании</h3><ul>" + "".join(company_lines) + "</ul>")
        if not parts:
            parts.append(f"<p>{escape(mailing.subject)}</p>")
        return "<html><body>" + "".join(parts) + "</body></html>"
