from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from app.core.config import Settings

BITRIX_FROM_EMAIL = "info@tdsm.ru"
BITRIX_FROM_NAME = "Ступинский Торговый Дом"
BITRIX_TO_EMAIL = "klavrenuk@yandex.ru"
BITRIX_TO_NAME = "klavrenuk"
BITRIX_TIMEOUT_SECONDS = 30.0


class BitrixError(RuntimeError):
    pass


def list_bitrix_recipients() -> list[dict[str, Any]]:
    return [
        {
            "id": 1,
            "bitrix_id": "hardcoded",
            "name": BITRIX_TO_NAME,
            "email": BITRIX_TO_EMAIL,
            "department": None,
        }
    ]


def _flatten(prefix: str, value: Any) -> list[tuple[str, str]]:
    if isinstance(value, dict):
        items: list[tuple[str, str]] = []
        for key, item in value.items():
            key_path = f"{prefix}[{key}]" if prefix else str(key)
            items.extend(_flatten(key_path, item))
        return items
    if isinstance(value, (list, tuple)):
        items = []
        for index, item in enumerate(value):
            items.extend(_flatten(f"{prefix}[{index}]", item))
        return items
    if isinstance(value, bool):
        return [(prefix, "Y" if value else "N")]
    if value is None:
        return []
    return [(prefix, str(value))]


async def _call(webhook_url: str, method: str, payload: dict[str, Any]) -> Any:
    url = f"{webhook_url.rstrip('/')}/{method}"
    form = urlencode(_flatten("", payload)).encode("utf-8")
    try:
        async with httpx.AsyncClient(timeout=BITRIX_TIMEOUT_SECONDS) as client:
            response = await client.post(
                url,
                content=form,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except httpx.HTTPError as exc:
        raise BitrixError(f"Битрикс24 недоступен: {exc}") from exc
    if response.status_code >= 400:
        raise BitrixError(f"Битрикс24 вернул HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise BitrixError("Битрикс24 вернул некорректный ответ") from exc
    if not isinstance(data, dict):
        raise BitrixError("Битрикс24 вернул некорректный ответ")
    if data.get("error"):
        description = data.get("error_description") or data.get("error")
        raise BitrixError(f"Битрикс24: {description}")
    return data.get("result")


async def _resolve_contact_id(webhook_url: str, email: str, name: str) -> int:
    result = await _call(
        webhook_url,
        "crm.duplicate.findbycomm",
        {"type": "EMAIL", "values": [email], "entity_type": "CONTACT"},
    )
    if isinstance(result, dict):
        contact_ids = result.get("CONTACT") or []
        if isinstance(contact_ids, list) and contact_ids:
            try:
                return int(contact_ids[0])
            except (TypeError, ValueError):
                pass
    created = await _call(
        webhook_url,
        "crm.contact.add",
        {
            "fields": {
                "NAME": name,
                "EMAIL": [{"VALUE": email, "VALUE_TYPE": "WORK"}],
            }
        },
    )
    try:
        return int(created)
    except (TypeError, ValueError) as exc:
        raise BitrixError("Битрикс24 не вернул ID контакта") from exc


async def _current_user_id(webhook_url: str) -> int:
    result = await _call(webhook_url, "profile", {})
    if isinstance(result, dict) and result.get("ID") is not None:
        try:
            return int(result["ID"])
        except (TypeError, ValueError):
            pass
    raise BitrixError("Битрикс24 не вернул ID пользователя вебхука")


async def send_email(
    settings: Settings,
    *,
    to_email: str,
    to_name: str | None = None,
    subject: str,
    body_html: str,
    attachments: list[dict[str, str]] | None = None,
) -> None:
    webhook_url = (settings.bitrix24_webhook_url or "").strip()
    if not webhook_url:
        raise BitrixError("BITRIX24_WEBHOOK_URL не настроен")
    contact_name = (to_name or to_email.split("@")[0]).strip() or to_email.split("@")[0]
    contact_id = await _resolve_contact_id(webhook_url, to_email, contact_name[:255])
    responsible_id = await _current_user_id(webhook_url)
    now = datetime.now(UTC)
    fields = {
        "SUBJECT": subject,
        "DESCRIPTION": body_html,
        "DESCRIPTION_TYPE": 3,
        "COMPLETED": "Y",
        "DIRECTION": 2,
        "OWNER_ID": contact_id,
        "OWNER_TYPE_ID": 3,
        "TYPE_ID": 4,
        "COMMUNICATIONS": [
            {"VALUE": to_email, "ENTITY_ID": contact_id, "ENTITY_TYPE_ID": 3}
        ],
        "START_TIME": now.isoformat(timespec="seconds"),
        "END_TIME": (now + timedelta(hours=1)).isoformat(timespec="seconds"),
        "RESPONSIBLE_ID": responsible_id,
        "SETTINGS": {
            "MESSAGE_FROM": f"{BITRIX_FROM_NAME} <{BITRIX_FROM_EMAIL}>",
            "DISABLE_SENDING_MESSAGE_COPY": "Y",
        },
    }
    if attachments:
        fields["FILES"] = [
            {"fileData": [item["filename"], item["data_base64"]]}
            for item in attachments
        ]
    await _call(webhook_url, "crm.activity.add", {"fields": fields})
