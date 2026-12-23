import re

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{8,}\d)")

_IGNORED_EMAIL_DOMAINS = {"example.com"}
_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")


def extract_emails(text: str | None) -> list[str]:
    if not text:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for match in EMAIL_RE.findall(text):
        email = match.strip().strip(".").lower()
        if email in seen or email.endswith(_IMAGE_EXTENSIONS):
            continue
        domain = email.split("@", 1)[1]
        if domain in _IGNORED_EMAIL_DOMAINS:
            continue
        seen.add(email)
        result.append(email)
    return result


def normalize_phone(raw: str) -> str | None:
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 10:
        return None

    if len(digits) == 10:
        return f"+7{digits}"
    if len(digits) == 11 and digits[0] in {"7", "8"}:
        return f"+7{digits[1:]}"
    if 10 <= len(digits) <= 15:
        return f"+{digits}"
    return f"+{digits[:15]}"


def extract_phones(text: str | None) -> list[str]:
    if not text:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for match in PHONE_RE.findall(text):
        if len(re.sub(r"\D", "", match)) not in range(10, 16):
            continue
        phone = normalize_phone(match)
        if not phone or phone in seen:
            continue
        seen.add(phone)
        result.append(phone)
    return result
