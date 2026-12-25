from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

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
from app.services.bitrix24 import list_bitrix_recipients


class MailingNotFoundError(LookupError):
    pass


class MailingConflictError(ValueError):
    pass


class MailingValidationError(ValueError):
    pass


class MailingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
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
        content_type: str | None = None,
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
            content_type=content_type,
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
        recipients_rows = self._build_recipients(payload.recipient_ids)
        items_rows = (
            await self._build_items(payload.item_ids)
            if payload.content_type == "products"
            else []
        )
        company_rows = (
            await self._build_companies(payload.company_ids)
            if payload.content_type == "companies"
            else []
        )
        mailing = Mailing(
            title=payload.title,
            subject=payload.subject,
            body=payload.body,
            content_type=payload.content_type,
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
        if payload.action == "send":
            self._complete_imitation(mailing)
        self.session.add(mailing)
        await self.repo.commit()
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
        recipients_rows = self._build_recipients(payload.recipient_ids)
        items_rows = (
            await self._build_items(payload.item_ids)
            if payload.content_type == "products"
            else []
        )
        company_rows = (
            await self._build_companies(payload.company_ids)
            if payload.content_type == "companies"
            else []
        )
        mailing.title = payload.title
        mailing.subject = payload.subject
        mailing.body = payload.body
        mailing.content_type = payload.content_type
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
        else:
            mailing.logs.append(MailingLog(level="info", message="Черновик отправлен"))
            self._complete_imitation(mailing)
        await self.repo.commit()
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

    def _build_recipients(self, recipient_ids: list[int]) -> list[MailingRecipient]:
        contacts = {int(contact["id"]): contact for contact in list_bitrix_recipients()}
        missing = [value for value in recipient_ids if value not in contacts]
        if missing:
            raise MailingValidationError(
                "Получатели не найдены: " + ", ".join(str(value) for value in missing)
            )
        rows: list[MailingRecipient] = []
        for recipient_id in recipient_ids:
            contact = contacts[recipient_id]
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

    @staticmethod
    def _complete_imitation(mailing: Mailing) -> None:
        now = datetime.now(UTC)
        mailing.status = "completed"
        mailing.started_at = now
        mailing.finished_at = now
        mailing.sent_count = len(mailing.recipients)
        mailing.error_count = 0
        for recipient in mailing.recipients:
            recipient.status = "sent"
            recipient.sent_at = now
            recipient.error = None
        mailing.logs.append(
            MailingLog(
                level="info",
                message=(
                    f"Имитация отправки: писем отправлено — "
                    f"{len(mailing.recipients)}, реальная отправка не выполнялась"
                ),
            )
        )
