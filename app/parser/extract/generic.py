from typing import Any

from bs4 import BeautifulSoup, Tag

from app.parser.models import ExtractedItem
from app.parser.normalize import (
    canonicalize_url,
    clean_text,
    extract_emails,
    extract_phones,
    find_article_in_text,
    normalize_article,
    normalize_phone,
)

MAX_CHARACTERISTICS = 40
MAX_DESCRIPTION_LENGTH = 5000


def _types(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def _iter_json_ld(soup: BeautifulSoup) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    scripts = soup.find_all("script", attrs={"type": "application/ld+json"})
    for script in scripts:
        raw = script.string or script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            import json

            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        stack: list[Any] = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                objects.append(node)
                graph = node.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
    return objects


def _extract_characteristics(node: Tag | BeautifulSoup) -> dict[str, str]:
    result: dict[str, str] = {}

    def add(key: str, value: str) -> None:
        key = clean_text(key).rstrip(":")
        value = clean_text(value)
        if not key or not value or len(key) > 120 or len(value) > 500:
            return
        lowered = key.casefold()
        if lowered in {"характеристика", "значение", "параметр", "наименование"}:
            return
        if key not in result and len(result) < MAX_CHARACTERISTICS:
            result[key] = value

    for row in node.select("table tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if len(cells) >= 2:
            add(cells[0].get_text(" "), " ".join(cell.get_text(" ") for cell in cells[1:]))
        elif len(cells) == 1:
            text = clean_text(cells[0].get_text(" "))
            if ":" in text:
                key, value = text.split(":", 1)
                add(key, value)

    for dt in node.select("dl dt"):
        dd = dt.find_next_sibling("dd")
        if dd is not None:
            add(dt.get_text(" "), dd.get_text(" "))

    return result


def _extract_contacts(soup: BeautifulSoup, visible_text: str) -> tuple[list[str], list[str]]:
    emails = extract_emails(visible_text)
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        if isinstance(href, str) and href.lower().startswith("mailto:"):
            address = href[7:].split("?", 1)[0]
            for email in extract_emails(address):
                if email not in emails:
                    emails.append(email)

    phones = extract_phones(visible_text)
    for anchor in soup.find_all("a", href=True):
        href = anchor.get("href")
        if isinstance(href, str) and href.lower().startswith("tel:"):
            phone = normalize_phone(href[4:])
            if phone and phone not in phones:
                phones.append(phone)

    return emails, phones


def _meta_content(soup: BeautifulSoup, *, name: str | None = None, prop: str | None = None) -> str:
    attrs: Any = {}
    if name:
        attrs["name"] = name
    if prop:
        attrs["property"] = prop
    tag = soup.find("meta", attrs=attrs)
    if tag is None:
        return ""
    value = tag.get("content")
    return clean_text(value) if isinstance(value, str) else ""


def _product_from_json_ld(
    obj: dict[str, Any],
    url: str,
    emails: list[str],
    phones: list[str],
) -> ExtractedItem | None:
    types = [item.lower() for item in _types(obj.get("@type"))]
    if not any("product" in item_type for item_type in types):
        return None

    name = clean_text(obj.get("name")) or None
    if not name:
        return None

    article = None
    for field in ("sku", "mpn", "productID", "gtin13", "gtin"):
        value = obj.get(field)
        if isinstance(value, (str, int)) and str(value).strip():
            article = normalize_article(str(value))
            break

    description = clean_text(obj.get("description")) or None
    if description and len(description) > MAX_DESCRIPTION_LENGTH:
        description = description[:MAX_DESCRIPTION_LENGTH].rstrip() + "…"

    characteristics: dict[str, str] = {}
    properties = obj.get("additionalProperty")
    if isinstance(properties, dict):
        properties = [properties]
    if isinstance(properties, list):
        for prop in properties:
            if not isinstance(prop, dict):
                continue
            key = clean_text(prop.get("name"))
            value = prop.get("value")
            if key and value is not None:
                text_value = clean_text(str(value))
                if text_value and len(characteristics) < MAX_CHARACTERISTICS:
                    characteristics[key] = text_value

    return ExtractedItem(
        url=url,
        name=name,
        article=article,
        description=description,
        characteristics=characteristics,
        emails=list(emails),
        phones=list(phones),
    )


def _extract_with_selectors(
    soup: BeautifulSoup,
    url: str,
    selectors: dict[str, Any],
    emails: list[str],
    phones: list[str],
) -> list[ExtractedItem]:
    container_selector = selectors.get("container") or selectors.get("item")
    if not container_selector:
        return []

    try:
        containers = soup.select(str(container_selector))
    except Exception:
        return []

    def text_of(node: Tag, selector: str | None) -> str:
        if not selector:
            return ""
        try:
            target = node.select_one(selector)
        except Exception:
            return ""
        return clean_text(target.get_text(" ")) if target is not None else ""

    items: list[ExtractedItem] = []
    for container in containers:
        name = text_of(container, selectors.get("name")) or None
        if not name:
            continue
        article = normalize_article(text_of(container, selectors.get("article")))
        description = text_of(container, selectors.get("description")) or None
        if description and len(description) > MAX_DESCRIPTION_LENGTH:
            description = description[:MAX_DESCRIPTION_LENGTH].rstrip() + "…"
        characteristics = _extract_characteristics(container)
        item_emails = list(emails)
        item_phones = list(phones)
        email_text = text_of(container, selectors.get("email"))
        if email_text:
            for email in extract_emails(email_text):
                if email not in item_emails:
                    item_emails.append(email)
        phone_text = text_of(container, selectors.get("phone"))
        if phone_text:
            for phone in extract_phones(phone_text):
                if phone not in item_phones:
                    item_phones.append(phone)
        items.append(
            ExtractedItem(
                url=url,
                name=name,
                article=article,
                description=description,
                characteristics=characteristics,
                emails=item_emails,
                phones=item_phones,
            )
        )
    return items


def extract_items(
    html: str,
    url: str,
    selectors: dict[str, Any] | None = None,
) -> list[ExtractedItem]:
    if not html:
        return []

    soup = BeautifulSoup(html, "lxml")
    json_ld_objects = _iter_json_ld(soup)

    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    visible_text = clean_text(soup.get_text(" ", strip=True))
    emails, phones = _extract_contacts(soup, visible_text)
    canonical_url = canonicalize_url(url) or url

    if selectors:
        selected = _extract_with_selectors(soup, canonical_url, selectors, emails, phones)
        if selected:
            return selected

    products: list[ExtractedItem] = []
    for obj in json_ld_objects:
        product = _product_from_json_ld(obj, canonical_url, emails, phones)
        if product is not None:
            products.append(product)
    if products:
        return products

    name = ""
    h1 = soup.find("h1")
    if h1 is not None:
        name = clean_text(h1.get_text(" "))
    if not name:
        name = _meta_content(soup, prop="og:title")
    if not name and soup.title is not None:
        name = clean_text(soup.title.get_text(" "))
    if not name:
        return []

    meta_description = _meta_content(soup, name="description")
    og_description = _meta_content(soup, prop="og:description")
    description_parts: list[str] = []
    for part in (meta_description, og_description):
        if part and part not in description_parts:
            description_parts.append(part)
    description = " ".join(description_parts)
    available = MAX_DESCRIPTION_LENGTH - (len(description) + 1 if description else 0)
    if available > 0:
        visible_excerpt = visible_text[:available].strip()
        if visible_excerpt:
            if description:
                description = f"{description} {visible_excerpt}".strip()
            else:
                description = visible_excerpt
    if len(description) > MAX_DESCRIPTION_LENGTH:
        description = description[:MAX_DESCRIPTION_LENGTH].rstrip() + "…"

    article = None
    itemprop_attrs: Any = {"itemprop": "sku"}
    article_tag = soup.find(attrs=itemprop_attrs)
    if article_tag is not None:
        content = article_tag.get("content")
        article = normalize_article(
            str(content) if isinstance(content, str) else article_tag.get_text(" ")
        )
    if not article:
        article = find_article_in_text(visible_text)

    characteristics = _extract_characteristics(soup)
    return [
        ExtractedItem(
            url=canonical_url,
            name=name,
            article=article,
            description=description,
            characteristics=characteristics,
            emails=emails,
            phones=phones,
        )
    ]
