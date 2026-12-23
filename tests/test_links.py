from app.parser.discovery.links import LinkFilter, extract_links


def test_extract_links_normalizes_and_skips_special() -> None:
    html = """
    <a href="/catalog/item/?utm_source=x#top">item</a>
    <a href="mailto:test@site.ru">mail</a>
    <a href="javascript:void(0)">js</a>
    <a href="https://other.ru/page">ext</a>
    """
    links = extract_links(html, "https://site.ru/")
    assert links == ["https://site.ru/catalog/item/", "https://other.ru/page"]


def test_link_filter_same_domain_and_patterns() -> None:
    link_filter = LinkFilter(
        base_url="https://www.site.ru/",
        start_urls=["https://www.site.ru/catalog"],
        include_patterns=[r"/catalog|/product"],
        exclude_patterns=[r"/login"],
        product_link_patterns=[r"/product"],
    )
    assert link_filter.accept("https://site.ru/catalog/item") is True
    assert link_filter.accept("https://site.ru/product/42") is True
    assert link_filter.accept("https://other.ru/catalog/item") is False
    assert link_filter.accept("https://site.ru/catalog/file.pdf") is False
    assert link_filter.accept("https://site.ru/login") is False
    assert link_filter.accept("https://site.ru/about") is False
    assert link_filter.is_product_link("https://site.ru/product/42") is True
