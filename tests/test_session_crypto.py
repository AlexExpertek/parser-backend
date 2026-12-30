import pytest

from app.core.exceptions import SessionCryptoError
from app.core.session_crypto import decrypt_session_payload, encrypt_session_payload


def test_session_payload_roundtrip() -> None:
    payload = {
        "storage_state": {
            "cookies": [{"name": "sid", "value": "secret", "domain": ".site.ru"}],
            "origins": [],
        },
        "http_cookies": [{"name": "sid", "value": "secret"}],
    }
    token = encrypt_session_payload(payload, "test-secret-key")
    assert token != str(payload)
    assert decrypt_session_payload(token, "test-secret-key") == payload


def test_session_payload_wrong_key() -> None:
    token = encrypt_session_payload({"a": 1}, "key-one")
    with pytest.raises(SessionCryptoError):
        decrypt_session_payload(token, "key-two")


def test_session_payload_corrupted_token() -> None:
    with pytest.raises(SessionCryptoError):
        decrypt_session_payload("not-a-fernet-token", "key")
