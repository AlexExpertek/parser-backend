import csv
import io
import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.contacts import ContactRepository
from app.repositories.items import ItemRepository

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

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


def sanitize_export_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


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
        return self._serialize(rows, file_format, f"run_{run_id}")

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
        return self._serialize(rows, file_format, "items")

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
            "contacts",
            columns=CONTACT_EXPORT_COLUMNS,
            sheet_title="contacts",
        )
