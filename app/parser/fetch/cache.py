import asyncio
import hashlib
from pathlib import Path


class RawHtmlCache:
    def __init__(self, root: Path, enabled: bool = True) -> None:
        self.root = root
        self.enabled = enabled

    @staticmethod
    def content_hash(html: str) -> str:
        return hashlib.sha256(html.encode("utf-8", errors="ignore")).hexdigest()

    def _write(self, path: Path, html: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")

    async def save(self, html: str) -> tuple[str | None, str]:
        digest = self.content_hash(html)
        if not self.enabled:
            return None, digest
        path = self.root / digest[:2] / f"{digest}.html"
        if not path.exists():
            await asyncio.to_thread(self._write, path, html)
        return str(path), digest
