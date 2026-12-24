import csv
import io
import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.items import ItemRepository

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
    ) -> list[list[object]]:
        rows = await self.items.export_rows(run_id=run_id, source_id=source_id, q=q)
        result: list[list[object]] = []
        for item, source_key, source_name in rows:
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
        if file_format == "csv":
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(EXPORT_COLUMNS)
            writer.writerows(rows)
            payload = buffer.getvalue().encode("utf-8-sig")
            return payload, f"{base_name}.csv", "text/csv; charset=utf-8"
        if file_format == "xlsx":
            from openpyxl import Workbook

            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "items"
            sheet.append(EXPORT_COLUMNS)
            for row in rows:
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
    ) -> tuple[bytes, str, str]:
        rows = await self._rows(run_id=run_id, source_id=source_id, q=q)
        return self._serialize(rows, file_format, "items")
