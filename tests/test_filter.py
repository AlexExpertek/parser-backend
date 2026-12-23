from app.parser.config import KeywordConfig
from app.parser.filter.keywords import KeywordMatcher


def _matcher() -> KeywordMatcher:
    config = KeywordConfig(
        terms=["нефтехимия", "нефтехим", "нефтехимический"],
        stop_words=[],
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
