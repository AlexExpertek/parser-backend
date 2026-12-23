import base64
import hashlib
import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.exceptions import SessionCryptoError


def _build_fernet(secret: str) -> Fernet:
    digest = hashlib.sha256(secret.encode("utf-8")).digest()
    key = base64.urlsafe_b64encode(digest)
    return Fernet(key)


def encrypt_session_payload(payload: dict[str, Any], secret: str) -> str:
    token = _build_fernet(secret).encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    return token.decode("ascii")


def decrypt_session_payload(token: str, secret: str) -> dict[str, Any]:
    try:
        raw = _build_fernet(secret).decrypt(token.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, TypeError, UnicodeError) as exc:
        raise SessionCryptoError("Unable to decrypt session payload") from exc
    if not isinstance(data, dict):
        raise SessionCryptoError("Session payload must be a JSON object")
    return data
