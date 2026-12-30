from app.parser.fetch.http_fetcher import HttpFetcher


async def test_http_fetcher_load_export_and_clear_cookies() -> None:
    fetcher = HttpFetcher()
    try:
        fetcher.load_cookies(
            [
                {"name": "sid", "value": "abc", "domain": "example.com", "path": "/"},
                {"name": "empty", "value": None},
            ]
        )
        exported = fetcher.export_cookies()
        assert any(cookie["name"] == "sid" and cookie["value"] == "abc" for cookie in exported)
        assert not any(cookie["name"] == "empty" for cookie in exported)
        fetcher.clear_cookies()
        assert fetcher.export_cookies() == []
    finally:
        await fetcher.close()
