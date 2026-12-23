import re

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_SPA_MARKERS = (
    'id="root"',
    "id='root'",
    'id="app"',
    "id='app'",
    "data-reactroot",
    "ng-version",
    "__next_data__",
    "window.__nuxt__",
    "window.__initial_state__",
)


def page_needs_browser(html: str, extracted_count: int) -> bool:
    if extracted_count > 0 or not html:
        return False
    lower = html.lower()
    if any(marker in lower for marker in _SPA_MARKERS):
        return True

    text = _SCRIPT_STYLE_RE.sub(" ", html)
    text = _TAG_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    script_count = lower.count("<script")
    return script_count >= 12 and len(text) < 600
