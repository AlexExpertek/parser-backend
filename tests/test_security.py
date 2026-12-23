from app.core.config import Settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hashing() -> None:
    encoded = hash_password("secret")
    assert encoded.startswith("scrypt$")
    assert verify_password("secret", encoded) is True
    assert verify_password("wrong", encoded) is False
    assert verify_password("secret", "broken") is False


def test_jwt_roundtrip() -> None:
    settings = Settings(
        jwt_secret="test-secret-key-with-at-least-32-bytes",
        jwt_algorithm="HS256",
    )
    token = create_access_token("admin", settings)
    assert decode_access_token(token, settings) == "admin"
    assert decode_access_token("not-a-token", settings) is None
