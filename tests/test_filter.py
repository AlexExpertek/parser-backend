from pathlib import Path

from app.parser.config import KeywordConfig, WeightedTerm, load_keywords
from app.parser.filter.keywords import KeywordMatcher


def _matcher() -> KeywordMatcher:
    config = KeywordConfig(
        terms=["нефтехимия", "нефтехим", "нефтехимический"],
        stop_words=[],
    )
    return KeywordMatcher.from_config(config)


def _aluminum_matcher() -> KeywordMatcher:
    config = KeywordConfig(
        priority_phrases=[
            WeightedTerm(term="алюминиевая лента АД31", weight=14.0),
            WeightedTerm(term="алюминиевая лента", weight=10.0),
            WeightedTerm(term="лента из алюминия", weight=9.0),
            WeightedTerm(term="алюминиевая лента 0,5 мм", weight=10.0),
        ],
        material_terms=["алюминий", "алюминиевый"],
        product_terms=["лента", "лист", "панель"],
        material_product_weight=4.0,
        boost_terms=["АД31", "АД31Т1", "ГОСТ 13726-2023"],
        boost_weight=1.0,
    )
    return KeywordMatcher.from_config(config)


def test_matches_name_and_wordforms() -> None:
    matcher = _matcher()
    result = matcher.match("Нефтехимическая продукция", None, None)
    assert result.keywords
    assert result.score > 0
    assert "нефтехимический" in result.keywords or "нефтехим" in result.keywords


def test_matches_description_and_characteristics() -> None:
    matcher = _matcher()
    result = matcher.match(
        "Полиэтилен",
        "Продукт для нефтехимии",
        {"Отрасль": "Нефтехимическая промышленность"},
    )
    assert "нефтехимия" in result.keywords
    assert result.score >= 2


def test_no_match() -> None:
    matcher = _matcher()
    result = matcher.match("Полиэтилен", "Пищевая промышленность", {"Марка": "15803"})
    assert result.keywords == []
    assert result.score == 0


def test_priority_phrase_with_alloy_matches_wordforms() -> None:
    matcher = _aluminum_matcher()
    result = matcher.match("Алюминиевая лента АД31Т1", "ГОСТ 13726-2023", None)
    assert "алюминиевая лента АД31" not in result.keywords
    assert "алюминиевая лента" in result.keywords
    assert "АД31" in result.keywords
    assert "ГОСТ 13726-2023" in result.keywords
    assert result.score > 0

    inflected = matcher.match("Алюминиевой ленты АД31", None, None)
    assert "алюминиевая лента АД31" in inflected.keywords
    assert "АД31" in inflected.keywords


def test_specific_phrase_scores_higher_than_generic_and_product_combo() -> None:
    matcher = _aluminum_matcher()
    specific = matcher.match("Алюминиевая лента АД31", None, None)
    generic_lenta = matcher.match("Алюминиевая лента", None, None)
    combo = matcher.match("Алюминиевая панель", None, None)
    assert specific.score > generic_lenta.score > combo.score > 0


def test_material_or_boost_alone_does_not_qualify() -> None:
    matcher = _aluminum_matcher()
    assert matcher.match("Алюминий", None, None).keywords == []
    assert matcher.match("АД31", None, None).keywords == []
    assert matcher.match("Алюминиевая лента", None, None).score > 0


def test_phrase_with_numbers_and_phrase_variants() -> None:
    matcher = _aluminum_matcher()
    zero_five = matcher.match("Алюминиевая лента 0,5 мм в наличии", None, None)
    assert "алюминиевая лента 0,5 мм" in zero_five.keywords
    reverse = matcher.match("Лента из алюминия", None, None)
    assert "лента из алюминия" in reverse.keywords


def test_repo_keywords_config_loads_and_matches() -> None:
    project_root = Path(__file__).resolve().parents[1]
    config = load_keywords(project_root / "config" / "keywords.yaml")
    matcher = KeywordMatcher.from_config(config)
    result = matcher.match(
        "Алюминиевая лента АД31",
        "Поставка алюминиевой ленты в рулонах по ГОСТ 13726-2023",
        {"Покрытие": "без покрытия"},
    )
    assert "алюминиевая лента АД31" in result.keywords
    assert "алюминиевая лента" in result.keywords
    assert "АД31" in result.keywords
    assert "АД31Е" not in result.keywords
    assert "ГОСТ 13726-2023" in result.keywords
    assert result.score >= 20
