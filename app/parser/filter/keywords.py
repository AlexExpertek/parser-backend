import re
from functools import lru_cache
from typing import Any

import pymorphy3

from app.parser.config import KeywordConfig
from app.parser.models import KeywordMatch

_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
_MORPH = pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=200_000)
def _lemma(token: str) -> str:
    parsed = _MORPH.parse(token)
    return parsed[0].normal_form if parsed else token


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text)]


def _lemmatize(text: str) -> set[str]:
    return {_lemma(token) for token in _tokens(text)}


def _characteristics_text(characteristics: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in characteristics.items():
        parts.append(str(key))
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
        else:
            parts.append(str(value))
    return " ".join(parts)


class KeywordMatcher:
    def __init__(self, config: KeywordConfig):
        self.terms = [term.strip() for term in config.terms if term and term.strip()]
        self.stop_words = {word.strip().lower() for word in config.stop_words if word.strip()}
        self._term_lemmas: dict[str, list[str]] = {}
        self._stop_lemmas = {_lemma(word) for word in self.stop_words}
        for term in self.terms:
            lemma = _lemma(term.lower())
            self._term_lemmas.setdefault(lemma, []).append(term)

    @classmethod
    def from_config(cls, config: KeywordConfig) -> "KeywordMatcher":
        return cls(config)

    @staticmethod
    def _field_match(
        text: str,
        terms: list[str],
        term_lemmas: dict[str, list[str]],
        stop_lemmas: set[str],
    ) -> list[str]:
        if not text:
            return []
        lower = text.lower()
        tokens = _tokens(text)
        lemmas = {lemma for token in tokens if (lemma := _lemma(token)) not in stop_lemmas}
        matched: list[str] = []
        for term in terms:
            term_lower = term.lower()
            term_lemma = _lemma(term_lower)
            substring_hit = len(term_lower) >= 5 and term_lower in lower
            lemma_hit = term_lemma in lemmas
            if not lemma_hit and not substring_hit:
                continue
            matched.append(term)
        return matched

    def match(
        self,
        name: str | None,
        description: str | None,
        characteristics: dict[str, Any] | None = None,
    ) -> KeywordMatch:
        fields = [
            (name or "", 2.0),
            (description or "", 1.0),
            (_characteristics_text(characteristics or {}), 1.0),
        ]
        matched: list[str] = []
        seen: set[str] = set()
        score = 0.0
        for text, weight in fields:
            field_hits = self._field_match(text, self.terms, self._term_lemmas, self._stop_lemmas)
            for term in field_hits:
                if term not in seen:
                    seen.add(term)
                    matched.append(term)
                score += weight
        return KeywordMatch(keywords=matched, score=score)
