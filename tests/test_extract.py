from pathlib import Path

from app.parser.extract.generic import extract_items

FIXTURES = Path(__file__).parent / "fixtures"


def test_extract_json_ld_product() -> None:
    html = (FIXTURES / "sample_product.html").read_text(encoding="utf-8")
    items = extract_items(html, "https://example-chem.ru/products/pe-15803")
    assert len(items) == 1
    item = items[0]
    assert item.name == "Полиэтилен высокого давления 15803-020"
    assert item.article == "PE-15803"
    assert "нефтехимической" in (item.description or "")
    assert item.characteristics["Марка"] == "15803-020"
    assert item.characteristics["Плотность"] == "0,918 г/см3"
    assert item.emails == ["sales@example-chem.ru"]
    assert item.phones == ["+74951234567"]


def test_extract_fallback_page() -> None:
    html = (FIXTURES / "fallback_product.html").read_text(encoding="utf-8")
    items = extract_items(html, "https://example-chem.ru/catalog/raw")
    assert len(items) == 1
    item = items[0]
    assert item.name == "Нефтехимическое сырьё"
    assert item.article == "NH-441"
    assert "нефтехимического" in (item.description or "")
    assert item.characteristics["Фасовка"] == "200 кг"
    assert item.characteristics["Температура плавления"] == "110 °C"
    assert "info@example-chem.ru" in item.emails
    assert "+78127654321" in item.phones


def test_extract_fallback_keeps_visible_text_with_meta_description() -> None:
    html = """
    <html><head>
      <meta name="description" content="Металлургическая доска объявлений">
      <title>Доска объявлений</title>
    </head><body>
      <h1>Доска объявлений</h1>
      <div class="listing">Лист алюминиевый квинтет 1,2х1200х3000</div>
    </body></html>
    """
    items = extract_items(html, "https://metaprom.ru/board-metal/")
    assert len(items) == 1
    description = items[0].description or ""
    assert "Металлургическая доска объявлений" in description
    assert "Лист алюминиевый" in description


def test_extract_with_selectors() -> None:
    html = """
    <div class="product">
      <span class="title">Нефтехимический реагент</span>
      <span class="sku">RE-01</span>
      <div class="desc">Описание реагента</div>
    </div>
    """
    items = extract_items(
        html,
        "https://site.ru/catalog/re-01",
        selectors={
            "container": ".product",
            "name": ".title",
            "article": ".sku",
            "description": ".desc",
        },
    )
    assert len(items) == 1
    assert items[0].name == "Нефтехимический реагент"
    assert items[0].article == "RE-01"
    assert items[0].description == "Описание реагента"
