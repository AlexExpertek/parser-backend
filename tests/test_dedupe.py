from app.parser.dedupe.dedupe import DedupeTracker


def test_dedupe_by_article_and_name() -> None:
    tracker = DedupeTracker()
    assert tracker.is_duplicate("Полиэтилен 15803", "PE-15803") is False
    tracker.add("Полиэтилен 15803", "PE-15803")
    assert tracker.is_duplicate("Другое имя", "pe-15803") is True
    assert tracker.is_duplicate(" полиэтилен   15803 ", None) is True
    assert tracker.is_duplicate("Другой товар", "OTHER-1") is False
