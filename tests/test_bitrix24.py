from typing import Any

import pytest

from app.core.config import Settings
from app.services import bitrix24


async def test_send_email_uses_hardcoded_sender_and_recipient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(webhook_url: str, method: str, payload: dict[str, Any]) -> Any:
        calls.append((method, payload))
        if method == "crm.duplicate.findbycomm":
            return {"CONTACT": ["42"]}
        if method == "profile":
            return {"ID": "135", "NAME": "Кирилл"}
        if method == "crm.activity.add":
            return 777
        raise AssertionError(method)

    monkeypatch.setattr(bitrix24, "_call", fake_call)
    settings = Settings(bitrix24_webhook_url="https://bitrix.example/rest/1/token/")

    await bitrix24.send_email(
        settings,
        to_email="klavrenuk@yandex.ru",
        to_name="klavrenuk",
        subject="Тема письма",
        body_html="<p>Текст</p>",
        attachments=[
            {"filename": "presentation.pdf", "data_base64": "aGVsbG8="},
            {"filename": "slides.pptx", "data_base64": "d29ybGQ="},
        ],
    )

    assert [method for method, _ in calls] == [
        "crm.duplicate.findbycomm",
        "profile",
        "crm.activity.add",
    ]
    assert calls[0][1] == {
        "type": "EMAIL",
        "values": ["klavrenuk@yandex.ru"],
        "entity_type": "CONTACT",
    }
    fields = calls[2][1]["fields"]
    assert fields["SUBJECT"] == "Тема письма"
    assert fields["DESCRIPTION"] == "<p>Текст</p>"
    assert fields["DESCRIPTION_TYPE"] == 2
    assert fields["COMPLETED"] == "Y"
    assert fields["DIRECTION"] == 2
    assert fields["TYPE_ID"] == 4
    assert fields["OWNER_ID"] == 42
    assert fields["OWNER_TYPE_ID"] == 3
    assert fields["RESPONSIBLE_ID"] == 135
    assert fields["COMMUNICATIONS"] == [
        {"VALUE": "klavrenuk@yandex.ru", "ENTITY_ID": 42, "ENTITY_TYPE_ID": 3}
    ]
    assert fields["SETTINGS"]["MESSAGE_FROM"] == "Ступинский Торговый Дом <info@tdsm.ru>"
    assert fields["SETTINGS"]["DISABLE_SENDING_MESSAGE_COPY"] == "Y"
    assert fields["FILES"] == [
        {"fileData": ["presentation.pdf", "aGVsbG8="]},
        {"fileData": ["slides.pptx", "d29ybGQ="]},
    ]
    assert fields["START_TIME"]
    assert fields["END_TIME"]


async def test_send_email_creates_contact_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(webhook_url: str, method: str, payload: dict[str, Any]) -> Any:
        calls.append((method, payload))
        if method == "crm.duplicate.findbycomm":
            return {}
        if method == "crm.contact.add":
            return 501
        if method == "profile":
            return {"ID": 7}
        if method == "crm.activity.add":
            return 778
        raise AssertionError(method)

    monkeypatch.setattr(bitrix24, "_call", fake_call)
    settings = Settings(bitrix24_webhook_url="https://bitrix.example/rest/1/token/")

    await bitrix24.send_email(
        settings,
        to_email="klavrenuk@yandex.ru",
        to_name="klavrenuk",
        subject="Тема",
        body_html="<p>Текст</p>",
    )

    assert [method for method, _ in calls] == [
        "crm.duplicate.findbycomm",
        "crm.contact.add",
        "profile",
        "crm.activity.add",
    ]
    contact_fields = calls[1][1]["fields"]
    assert contact_fields["NAME"] == "klavrenuk"
    assert contact_fields["EMAIL"] == [
        {"VALUE": "klavrenuk@yandex.ru", "VALUE_TYPE": "WORK"}
    ]
    activity_fields = calls[3][1]["fields"]
    assert activity_fields["OWNER_ID"] == 501
    assert activity_fields["COMMUNICATIONS"] == [
        {"VALUE": "klavrenuk@yandex.ru", "ENTITY_ID": 501, "ENTITY_TYPE_ID": 3}
    ]


def test_flatten_encodes_nested_fields() -> None:
    assert bitrix24._flatten(
        "",
        {
            "fields": {
                "NAME": "klavrenuk",
                "EMAIL": [{"VALUE": "klavrenuk@yandex.ru", "VALUE_TYPE": "WORK"}],
                "SETTINGS": {"DISABLE_SENDING_MESSAGE_COPY": "Y"},
                "EMPTY": None,
            }
        },
    ) == [
        ("fields[NAME]", "klavrenuk"),
        ("fields[EMAIL][0][VALUE]", "klavrenuk@yandex.ru"),
        ("fields[EMAIL][0][VALUE_TYPE]", "WORK"),
        ("fields[SETTINGS][DISABLE_SENDING_MESSAGE_COPY]", "Y"),
    ]


async def test_send_email_targets_given_recipient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(webhook_url: str, method: str, payload: dict[str, Any]) -> Any:
        calls.append((method, payload))
        if method == "crm.duplicate.findbycomm":
            return {}
        if method == "crm.contact.add":
            return 900
        if method == "profile":
            return {"ID": 135}
        if method == "crm.activity.add":
            return 901
        raise AssertionError(method)

    monkeypatch.setattr(bitrix24, "_call", fake_call)
    settings = Settings(bitrix24_webhook_url="https://bitrix.example/rest/1/token/")

    await bitrix24.send_email(
        settings,
        to_email="client@example.ru",
        to_name="ООО Клиент",
        subject="Предложение",
        body_html="<p>Текст</p>",
    )

    assert calls[0][1]["values"] == ["client@example.ru"]
    assert calls[1][1]["fields"]["NAME"] == "ООО Клиент"
    assert calls[1][1]["fields"]["EMAIL"] == [
        {"VALUE": "client@example.ru", "VALUE_TYPE": "WORK"}
    ]
    fields = calls[3][1]["fields"]
    assert fields["COMMUNICATIONS"] == [
        {"VALUE": "client@example.ru", "ENTITY_ID": 900, "ENTITY_TYPE_ID": 3}
    ]
    assert fields["SETTINGS"]["MESSAGE_FROM"] == "Ступинский Торговый Дом <info@tdsm.ru>"


async def test_send_email_requires_webhook_url() -> None:
    settings = Settings(bitrix24_webhook_url=None)
    with pytest.raises(bitrix24.BitrixError, match="BITRIX24_WEBHOOK_URL"):
        await bitrix24.send_email(
            settings,
            to_email="klavrenuk@yandex.ru",
            subject="Тема",
            body_html="<p>Текст</p>",
        )


async def test_send_email_propagates_bitrix_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_call(webhook_url: str, method: str, payload: dict[str, Any]) -> Any:
        if method == "crm.duplicate.findbycomm":
            return {"CONTACT": ["42"]}
        if method == "profile":
            return {"ID": "135"}
        raise bitrix24.BitrixError("Битрикс24: Email send error")

    monkeypatch.setattr(bitrix24, "_call", fake_call)
    settings = Settings(bitrix24_webhook_url="https://bitrix.example/rest/1/token/")

    with pytest.raises(bitrix24.BitrixError, match="Email send error"):
        await bitrix24.send_email(
            settings,
            to_email="klavrenuk@yandex.ru",
            subject="Тема",
            body_html="<p>Текст</p>",
        )
