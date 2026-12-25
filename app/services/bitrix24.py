from typing import Any

# Заглушка Bitrix24 REST API (mock-режим): 3 тестовых контакта.
# При подключении реального Битрикс24 заменить на методы user.get / department.get
# или crm.contact.list через входящий webhook (BITRIX24_WEBHOOK_URL).
MOCK_BITRIX_RECIPIENTS: list[dict[str, Any]] = [
    {
        "id": 1,
        "bitrix_id": "101",
        "name": "Иван Петров",
        "email": "ivan.petrov@example.ru",
        "department": "Отдел продаж",
    },
    {
        "id": 2,
        "bitrix_id": "102",
        "name": "Мария Смирнова",
        "email": "maria.smirnova@example.ru",
        "department": "Отдел закупок",
    },
    {
        "id": 3,
        "bitrix_id": "103",
        "name": "Алексей Иванов",
        "email": "alexey.ivanov@example.ru",
        "department": "Дирекция",
    },
]


def list_bitrix_recipients() -> list[dict[str, Any]]:
    return [dict(item) for item in MOCK_BITRIX_RECIPIENTS]


def get_bitrix_recipient(recipient_id: int) -> dict[str, Any] | None:
    for item in MOCK_BITRIX_RECIPIENTS:
        if int(item["id"]) == recipient_id:
            return dict(item)
    return None
