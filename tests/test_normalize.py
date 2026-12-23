from app.parser.normalize import (
    canonicalize_url,
    clean_text,
    extract_emails,
    extract_phones,
    find_article_in_text,
    normalize_article,
    normalize_phone,
)
from app.parser.normalize.text import root_domain


def test_clean_text_collapses_whitespace() -> None:
    assert clean_text("  Привет \n  мир\t! ") == "Привет мир !"


def test_canonicalize_url_drops_fragment_tracking() -> None:
    url = "HTTPS://Example.COM/catalog/item/?utm_source=x&b=2&a=1#section"
    assert canonicalize_url(url) == "https://example.com/catalog/item/?a=1&b=2"


def test_canonicalize_url_joins_relative() -> None:
    assert canonicalize_url("/about", "https://site.ru/catalog/") == "https://site.ru/about"


def test_root_domain_strips_www() -> None:
    assert root_domain("WWW.Site.RU") == "site.ru"
    assert root_domain("site.ru") == "site.ru"


def test_extract_emails_unique_and_lowercased() -> None:
    text = "Пишите: Sales@Site.RU, sales@site.ru; icon@2x.png"
    assert extract_emails(text) == ["sales@site.ru"]


def test_normalize_phone_russian_formats() -> None:
    assert normalize_phone("8 (495) 123-45-67") == "+74951234567"
    assert normalize_phone("+7 495 123 45 67") == "+74951234567"
    assert normalize_phone("4951234567") == "+74951234567"
    assert normalize_phone("123") is None


def test_extract_phones_deduplicates() -> None:
    text = "Тел. +7 (495) 123-45-67 или 8 495 123 45 67"
    assert extract_phones(text) == ["+74951234567"]


def test_article_extraction() -> None:
    assert normalize_article("  ab-12 ") == "AB-12"
    assert find_article_in_text("Артикул: NH-441") == "NH-441"
