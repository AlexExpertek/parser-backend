import asyncio
from pathlib import Path

from app.parser.fetch.cache import RawHtmlCache
from app.parser.fetch.detection import page_needs_browser


async def test_cache_saves_and_hashes(tmp_path) -> None:
    cache = RawHtmlCache(tmp_path / "raw")
    path, digest = await cache.save("<html>ok</html>")
    assert path is not None
    assert len(digest) == 64
    content = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
    assert content == "<html>ok</html>"


def test_detection_for_spa() -> None:
    spa_html = '<html><body><div id="root"></div><script src="a.js"></script></body></html>'
    assert page_needs_browser(spa_html, 0) is True
    assert page_needs_browser("<html><body><h1>Товар</h1></body></html>", 0) is False
    assert page_needs_browser('<html><body><div id="root"></div></body></html>', 1) is False
