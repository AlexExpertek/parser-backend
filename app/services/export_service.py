import csv
import io
import json
import re
from datetime import date
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.contacts import ContactRepository
from app.repositories.items import ItemRepository
from app.repositories.mailings import MailingsRepository

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_PHONE_EXPORT_RE = re.compile(r"^\+\d[\d\s().-]{8,}$")

CONTACT_SOURCE_LABELS = {
    "product": "Товар",
    "company_site": "Сайт компании",
    "checko": "Checko",
    "catalog": "Каталог",
}

CONTACT_EXPORT_COLUMNS = [
    "ID",
    "E-mail",
    "Телефон",
    "Компания",
    "Источник",
    "Контекст",
    "URL источника",
    "Задача",
    "Сферы",
    "Дата",
]

MAILING_EXPORT_COLUMNS = [
    "ID",
    "Название",
    "Заголовок",
    "Статус",
    "Получателей",
    "Отправлено",
    "Ошибок",
    "Автор",
    "Создана",
    "Завершена",
    "Вложений",
]

MAILING_STATUS_LABELS = {
    "draft": "Черновик",
    "queued": "В очереди",
    "running": "Отправляется",
    "completed": "Отправлено",
    "failed": "Ошибка",
    "cancelled": "Отменена",
}


def sanitize_export_cell(value: object) -> object:
    if isinstance(value, str):
        if _PHONE_EXPORT_RE.match(value):
            return value
        if value.startswith(_FORMULA_PREFIXES):
            return "'" + value
    return value


def export_date_suffix() -> str:
    return date.today().strftime("%d_%m_%Y")


def export_content_disposition(filename: str, ascii_prefix: str) -> str:
    extension = filename.rsplit(".", 1)[-1] if "." in filename else "bin"
    fallback = f"{ascii_prefix}_{export_date_suffix()}.{extension}"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename)}"


EXPORT_COLUMNS = [
    "ID",
    "Наименование",
    "Артикул",
    "E-mail",
    "Телефон",
    "E-mail (все)",
    "Телефоны (все)",
    "Описание",
    "Характеристики",
    "URL страницы",
    "Источник",
    "Ключевые слова",
    "Сферы",
    "Скоринг",
    "Дата",
]


class ExportService:
    def __init__(self, session: AsyncSession) -> None:
        self.items = ItemRepository(session)
        self.contacts = ContactRepository(session)
        self.mailings = MailingsRepository(session)

    async def _rows(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
        sort_by: str | None = None,
        sort_order: str = "desc",
    ) -> list[list[object]]:
        rows = await self.items.export_rows(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        result: list[list[object]] = []
        for item, source_key, source_name in rows:
            industry_names = sorted((industry.name for industry in item.industries), key=str.lower)
            result.append(
                [
                    item.id,
                    item.name or "",
                    item.article or "",
                    item.email or "",
                    item.phone or "",
                    ", ".join(item.emails or []),
                    ", ".join(item.phones or []),
                    item.description or "",
                    json.dumps(item.characteristics or {}, ensure_ascii=False),
                    item.url,
                    f"{source_name} ({source_key})",
                    ", ".join(item.keywords or []),
                    ", ".join(industry_names),
                    item.score,
                    item.created_at.isoformat() if item.created_at else "",
                ]
            )
        return result

    def _serialize(
        self,
        rows: list[list[object]],
        file_format: str,
        base_name: str,
        *,
        columns: list[str] | None = None,
        sheet_title: str = "items",
    ) -> tuple[bytes, str, str]:
        header = columns or EXPORT_COLUMNS
        safe_rows = [[sanitize_export_cell(value) for value in row] for row in rows]
        if file_format == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(header)
            writer.writerows(safe_rows)
            payload = buffer.getvalue().encode("utf-8-sig")
            return payload, f"{base_name}.csv", "text/csv; charset=utf-8"
        if file_format == "xlsx":
            from openpyxl import Workbook

            workbook = Workbook()
            sheet = workbook.active
            sheet.title = sheet_title
            sheet.append(header)
            for row in safe_rows:
                sheet.append(row)
            buffer_bytes = io.BytesIO()
            workbook.save(buffer_bytes)
            return (
                buffer_bytes.getvalue(),
                f"{base_name}.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        raise ValueError(f"Unsupported export format: {file_format}")

    async def build(self, run_id: int, file_format: str) -> tuple[bytes, str, str]:
        rows = await self._rows(run_id=run_id)
        return self._serialize(
            rows, file_format, f"Задача_{run_id}_{export_date_suffix()}"
        )

    async def build_items(
        self,
        file_format: str,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
        sort_by: str | None = None,
        sort_order: str = "desc",
    ) -> tuple[bytes, str, str]:
        rows = await self._rows(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        return self._serialize(
            rows, file_format, f"Товары_{export_date_suffix()}"
        )

    async def build_contacts(
        self,
        file_format: str,
        *,
        run_id: int | None = None,
        company_id: int | None = None,
        q: str | None = None,
        source_type: str | None = None,
        email_only: bool = False,
        industry_id: int | None = None,
    ) -> tuple[bytes, str, str]:
        contacts = await self.contacts.export_contacts(
            run_id=run_id,
            company_id=company_id,
            q=q,
            source_type=source_type,
            email_only=email_only,
            industry_id=industry_id,
        )
        rows: list[list[object]] = []
        for contact in contacts:
            rows.append(
                [
                    contact.id,
                    contact.email or "",
                    contact.phone or "",
                    contact.company_name or "",
                    CONTACT_SOURCE_LABELS.get(contact.source_type, contact.source_type),
                    contact.context_name or "",
                    contact.source_url or "",
                    contact.run_id if contact.run_id is not None else "",
                    ", ".join(
                        sorted(
                            (industry.name for industry in contact.industries),
                            key=str.lower,
                        )
                    ),
                    contact.created_at.isoformat() if contact.created_at else "",
                ]
            )
        return self._serialize(
            rows,
            file_format,
            f"Контакты_{export_date_suffix()}",
            columns=CONTACT_EXPORT_COLUMNS,
            sheet_title="contacts",
        )

    async def build_mailings(
        self,
        file_format: str,
        *,
        q: str | None = None,
        status: str | None = None,
        content: str | None = None,
        created_by: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[bytes, str, str]:
        mailings, _ = await self.mailings.list_mailings(
            limit=None,
            q=q,
            status=status,
            content=content,
            created_by=created_by,
            date_from=date_from,
            date_to=date_to,
            sort_by=sort_by,
            sort_order=sort_order,
        )
        rows: list[list[object]] = []
        for mailing in mailings:
            rows.append(
                [
                    mailing.id,
                    mailing.title,
                    mailing.subject,
                    MAILING_STATUS_LABELS.get(mailing.status, mailing.status),
                    mailing.recipients_count,
                    mailing.sent_count,
                    mailing.error_count,
                    mailing.created_by or "",
                    mailing.created_at.isoformat() if mailing.created_at else "",
                    mailing.finished_at.isoformat() if mailing.finished_at else "",
                    len(mailing.attachments),
                ]
            )
        return self._serialize(
            rows,
            file_format,
            f"Рассылки_{export_date_suffix()}",
            columns=MAILING_EXPORT_COLUMNS,
            sheet_title="mailings",
        )
