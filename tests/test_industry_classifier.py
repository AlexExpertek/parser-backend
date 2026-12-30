from app.parser.filter.industries import IndustryClassifier, IndustryRule


def test_classifier_matches_morphology_and_prefers_deepest() -> None:
    classifier = IndustryClassifier(
        [
            IndustryRule(id=1, parent_id=None, name="Строительство", keywords=("фасад",)),
            IndustryRule(id=2, parent_id=1, name="Фасады", keywords=("фасады",)),
            IndustryRule(id=3, parent_id=None, name="Нефтехимия", keywords=("труба",)),
        ]
    )

    matched = classifier.match("Лента для вентилируемых фасадов", None, {})

    assert matched == [2]


def test_classifier_keeps_multiple_top_industries() -> None:
    classifier = IndustryClassifier(
        [
            IndustryRule(id=5, parent_id=None, name="Первая", keywords=("лента",)),
            IndustryRule(id=4, parent_id=None, name="Вторая", keywords=("лента",)),
        ]
    )

    assert classifier.match("Алюминиевая лента", None, {}) == [4, 5]


def test_classifier_chooses_industry_with_more_keyword_hits() -> None:
    classifier = IndustryClassifier(
        [
            IndustryRule(id=1, parent_id=None, name="Одна", keywords=("лента", "фасад")),
            IndustryRule(id=2, parent_id=None, name="Другая", keywords=("лента", "кровля")),
        ]
    )

    assert classifier.match("Лента для фасада", None, {}) == [1]


def test_classifier_returns_empty_when_no_keywords_match() -> None:
    classifier = IndustryClassifier(
        [IndustryRule(id=1, parent_id=None, name="Строительство", keywords=("фасад",))]
    )

    assert classifier.match("Алюминиевая фольга", "упаковка", {}) == []
    assert IndustryClassifier([]).match("Лента", None, {}) == []
