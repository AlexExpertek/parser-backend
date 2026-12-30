import re
from html import escape

from bs4 import BeautifulSoup

BRAND_NAME = "Ступинский Торговый Дом"
_DARK = "#142632"
_ACCENT = "#007b95"
_ACCENT_LIGHT = "#64bcd8"
_SOFT = "#bbd3e3"
_BG = "#f2f5f6"
_SURFACE = "#f5f7f8"
_INK = "#22313c"
_TEXT = "#465966"
_MUTED = "#5b6c78"
_BORDER = "#d4dfe4"

_TAG_RE = re.compile(r"<[a-zA-Z][^>]*>")

_CONTENT_STYLES = {
    "p": f"margin:0 0 14px;font-size:15px;line-height:1.65;color:{_TEXT};",
    "strong": f"font-weight:bold;color:{_INK};",
    "b": f"font-weight:bold;color:{_INK};",
    "em": "font-style:italic;",
    "i": "font-style:italic;",
    "u": "text-decoration:underline;",
    "s": "text-decoration:line-through;",
    "a": f"color:{_ACCENT};text-decoration:underline;",
    "ul": "margin:0 0 14px;padding-left:22px;",
    "ol": "margin:0 0 14px;padding-left:22px;",
    "li": f"margin:0 0 6px;font-size:15px;line-height:1.6;color:{_TEXT};",
    "h1": f"margin:22px 0 12px;font-size:22px;line-height:1.3;color:{_INK};font-weight:bold;",
    "h2": f"margin:20px 0 10px;font-size:19px;line-height:1.35;color:{_INK};font-weight:bold;",
    "h3": f"margin:18px 0 8px;font-size:16px;line-height:1.4;color:{_INK};font-weight:bold;",
    "blockquote": (
        f"margin:0 0 14px;padding:10px 16px;border-left:3px solid {_ACCENT_LIGHT};"
        f"background-color:{_SURFACE};color:{_TEXT};"
    ),
    "hr": f"margin:20px 0;border:0;border-top:1px solid {_BORDER};",
    "img": "display:block;max-width:100%;height:auto;border-radius:8px;",
    "code": (
        f"font-family:Consolas,Menlo,monospace;font-size:13px;background-color:{_BG};"
        "padding:2px 4px;border-radius:4px;"
    ),
    "pre": (
        f"margin:0 0 14px;padding:12px 16px;background-color:{_BG};border-radius:8px;"
        "font-family:Consolas,Menlo,monospace;font-size:13px;white-space:pre-wrap;"
    ),
}


def _format_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} МБ"
    if size >= 1024:
        return f"{max(1, round(size / 1024))} КБ"
    return f"{size} Б"


def _style_fragment(content: str) -> str:
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for tag_name, style in _CONTENT_STYLES.items():
        for element in soup.find_all(tag_name):
            existing = str(element.get("style", "")).strip().rstrip(";")
            element["style"] = f"{existing}; {style}" if existing else style
    for link in soup.find_all("a"):
        link["target"] = "_blank"
        link["rel"] = "noopener noreferrer"
    return str(soup)


def _content_html(body: str | None) -> str:
    if not body or not body.strip():
        return ""
    if _TAG_RE.search(body):
        return _style_fragment(body)
    text = escape(body.strip()).replace("\n", "<br>")
    return _style_fragment(f"<p>{text}</p>")


def _attachments_html(attachments: list[tuple[str, int]]) -> str:
    if not attachments:
        return ""
    rows: list[str] = []
    for filename, size in attachments:
        rows.append(
            "<tr>"
            f'<td style="padding:7px 0;font-size:14px;line-height:1.4;color:{_INK};">'
            f'<span style="color:{_ACCENT};">&#128206;</span>&nbsp; '
            f"{escape(filename)}"
            "</td>"
            f'<td align="right" style="padding:7px 0 7px 12px;font-size:12px;color:{_MUTED};'
            'white-space:nowrap;">'
            f"{escape(_format_size(size))}"
            "</td>"
            "</tr>"
        )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="margin-top:24px;background-color:{_SURFACE};border:1px solid {_BORDER};'
        'border-radius:12px;">'
        '<tr><td style="padding:14px 18px 4px;font-size:11px;font-weight:bold;'
        f'color:{_ACCENT};letter-spacing:0.8px;text-transform:uppercase;">Вложения</td></tr>'
        '<tr><td style="padding:2px 18px 10px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        + "".join(rows)
        + "</table></td></tr></table>"
    )


def render_email_html(
    *,
    subject: str,
    body: str | None,
    attachments: list[tuple[str, int]] | None = None,
) -> str:
    safe_subject = escape(subject.strip())
    content = _content_html(body)
    attachments_block = _attachments_html(attachments or [])
    title_html = (
        f'<h1 style="margin:0 0 20px;font-size:22px;line-height:1.3;color:{_INK};'
        f'font-weight:bold;">{safe_subject}</h1>'
        if safe_subject
        else ""
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background-color:{_BG};font-family:Arial,Helvetica,sans-serif;color:{_INK};">'
        '<tr><td align="center" style="padding:28px 12px;">'
        '<table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:100%;max-width:640px;background-color:#ffffff;border:1px solid {_BORDER};'
        'border-radius:12px;border-collapse:separate;">'
        '<tr><td style="background-color:'
        f"{_DARK};padding:24px 32px;border-bottom:4px solid {_ACCENT};"
        'border-radius:12px 12px 0 0;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
        "<tr>"
        '<td style="font-size:20px;font-weight:bold;color:#ffffff;letter-spacing:0.3px;">'
        f"{escape(BRAND_NAME)}</td>"
        f'<td align="right" style="font-size:10.5px;color:{_SOFT};letter-spacing:1.2px;'
        'text-transform:uppercase;white-space:nowrap;">Официальное письмо</td>'
        "</tr></table></td></tr>"
        '<tr><td style="padding:32px 32px 30px;">'
        f"{title_html}{content}{attachments_block}"
        "</td></tr>"
        '<tr><td style="padding:16px 32px;background-color:'
        f'{_SURFACE};border-top:1px solid {_BORDER};'
        f'border-radius:0 0 12px 12px;font-size:12px;line-height:1.5;color:{_MUTED};">'
        f"Письмо от компании «{escape(BRAND_NAME)}»"
        "</td></tr>"
        "</table>"
        "</td></tr></table>"
        "<!--"
    )
