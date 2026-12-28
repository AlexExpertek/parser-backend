from datetime import UTC, date, datetime
from html import escape
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import (
    Company,
    Item,
    Mailing,
    MailingCompany,
    MailingItem,
    MailingLog,
    MailingRecipient,
)
from app.repositories.mailings import MailingsRepository
from app.schemas.mailing import MailingCreateRequest
from app.services.bitrix24 import (
    BITRIX_FROM_EMAIL,
    BITRIX_TO_EMAIL,
    BitrixError,
    list_bitrix_recipients,
    send_email,
)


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

    async def create(self, payload: MailingCreateRequest, username: str) -> Mailing:
        recipients_rows = self._build_recipients()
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
        recipients_rows = self._build_recipients()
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

    def _build_recipients(self) -> list[MailingRecipient]:
        contacts = list_bitrix_recipients()
        rows: list[MailingRecipient] = []
        for contact in contacts:
            rows.append(
                MailingRecipient(
                    bitrix_id=str(contact["bitrix_id"]),
                    name=str(contact["name"]),
                    email=str(contact["email"]),
                    department=(
                        str(contact["department"])
                        if contact.get("department")
                        else None
                    ),
                    status="pending",
                )
            )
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
        try:
            await send_email(
                self.settings,
                subject=mailing.subject,
                body_html=self._build_body_html(mailing),
            )
        except BitrixError as exc:
            error_text = str(exc)
            mailing.status = "failed"
            mailing.finished_at = datetime.now(UTC)
            mailing.sent_count = 0
            mailing.error_count = len(mailing.recipients)
            mailing.error_message = error_text
            for recipient in mailing.recipients:
                recipient.status = "failed"
                recipient.error = error_text
                recipient.sent_at = None
            mailing.logs.append(
                MailingLog(
                    level="error",
                    message=f"Ошибка отправки через Битрикс24: {error_text}",
                )
            )
            return
        finished = datetime.now(UTC)
        mailing.status = "completed"
        mailing.finished_at = finished
        mailing.sent_count = len(mailing.recipients)
        mailing.error_count = 0
        mailing.error_message = None
        for recipient in mailing.recipients:
            recipient.status = "sent"
            recipient.sent_at = finished
            recipient.error = None
        mailing.logs.append(
            MailingLog(
                level="info",
                message=(
                    f"Письмо отправлено через Битрикс24 на {BITRIX_TO_EMAIL} "
                    f"(отправитель {BITRIX_FROM_EMAIL})"
                ),
            )
        )

    @staticmethod
    def _build_body_html(mailing: Mailing) -> str:
        parts: list[str] = []
        if mailing.body:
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
