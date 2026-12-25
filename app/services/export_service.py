import csv
import io
import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.items import ItemRepository

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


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

    async def _rows(
        self,
        *,
        run_id: int | None = None,
        source_id: int | None = None,
        q: str | None = None,
        industry_id: int | None = None,
    ) -> list[list[object]]:
        rows = await self.items.export_rows(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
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
    ) -> tuple[bytes, str, str]:
        safe_rows = [[sanitize_export_cell(value) for value in row] for row in rows]
        if file_format == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(EXPORT_COLUMNS)
            writer.writerows(safe_rows)
            payload = buffer.getvalue().encode("utf-8-sig")
            return payload, f"{base_name}.csv", "text/csv; charset=utf-8"
        if file_format == "xlsx":
            from openpyxl import Workbook

            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "items"
            sheet.append(EXPORT_COLUMNS)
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
    ) -> tuple[bytes, str, str]:
        rows = await self._rows(
            run_id=run_id,
            source_id=source_id,
            q=q,
            industry_id=industry_id,
        )
        return self._serialize(rows, file_format, "items")
