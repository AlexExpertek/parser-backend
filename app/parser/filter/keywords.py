import re
from functools import lru_cache
from typing import Any

import pymorphy3

from app.parser.config import KeywordConfig
from app.parser.models import KeywordMatch

_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
_PHRASE_TOKEN_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+(?:[.,\-][A-Za-zА-Яа-яЁё0-9]+)*")
_MORPH = pymorphy3.MorphAnalyzer()

# Field weights for priority phrases and legacy terms.
_NAME_WEIGHT = 1.5
_TEXT_WEIGHT = 1.0


@lru_cache(maxsize=200_000)
def _lemma(token: str) -> str:
    parsed = _MORPH.parse(token)
    return parsed[0].normal_form if parsed else token


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text)]


def _lemmatize(text: str) -> set[str]:
    return {_lemma(token) for token in _tokens(text)}


def _raw_phrase_tokens(text: str) -> list[str]:
    return [token.lower() for token in _PHRASE_TOKEN_RE.findall(text)]


def _phrase_lemmas(text: str) -> list[str]:
    """Ordered lemmas for phrase matching; keeps numbers/codes/gost tokens intact."""
    return [_lemma(token) for token in _raw_phrase_tokens(text)]


def _match_sequence(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    first = needle[0]
    size = len(needle)
    for index in range(len(haystack) - size + 1):
        if haystack[index] == first and haystack[index : index + size] == needle:
            return True
    return False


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
        # Legacy flat terms (kept for backward compatibility with simple configs).
        self.terms = [term.strip() for term in config.terms if term and term.strip()]
        self.stop_words = {word.strip().lower() for word in config.stop_words if word.strip()}
        self._term_lemmas: dict[str, list[str]] = {}
        self._stop_lemmas = {_lemma(word) for word in self.stop_words}
        for term in self.terms:
            lemma = _lemma(term.lower())
            self._term_lemmas.setdefault(lemma, []).append(term)

        # Priority phrases: list of (configured term, lemma sequence, weight).
        self._priority_phrases: list[tuple[str, list[str], float]] = []
        for item in config.priority_phrases:
            term = item.term.strip()
            sequence = _phrase_lemmas(term)
            if term and sequence:
                self._priority_phrases.append((term, sequence, float(item.weight)))

        # Material + product composition: material and product must both be present.
        self._material_terms = self._prepare_terms(config.material_terms)
        self._product_terms = self._prepare_terms(config.product_terms)
        self._material_product_weight = float(config.material_product_weight)

        # Boosts (alloys, coatings, standards, industries) only increase score
        # and never qualify an item on their own.
        # Codes with digits (АД31, АМг2, ГОСТ 13726-2023) match raw lowercase tokens
        # so pymorphy does not collapse АД31Е into АД31.
        self._boost_terms: list[tuple[str, list[str], bool]] = []
        for raw in config.boost_terms:
            term = raw.strip()
            if not term:
                continue
            is_code = any(char.isdigit() for char in term)
            sequence = _raw_phrase_tokens(term) if is_code else _phrase_lemmas(term)
            if sequence:
                self._boost_terms.append((term, sequence, is_code))
        self._boost_weight = float(config.boost_weight)

    @staticmethod
    def _prepare_terms(terms: list[str]) -> list[tuple[str, list[str]]]:
        prepared: list[tuple[str, list[str]]] = []
        for raw in terms:
            term = raw.strip()
            sequence = _phrase_lemmas(term)
            if term and sequence:
                prepared.append((term, sequence))
        return prepared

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

    @staticmethod
    def _boost_matches(field_lemmas: list[str], needle: list[str]) -> bool:
        if not needle:
            return False
        if len(needle) > 1:
            return _match_sequence(field_lemmas, needle)
        term = needle[0]
        if term in field_lemmas:
            return True
        # Alloy/state codes like АД31 in АД31Т1, АМг2 in АМг2М.
        return len(term) >= 3 and any(token.startswith(term) for token in field_lemmas)

    def _legacy_match(
        self,
        name: str | None,
        description: str | None,
        characteristics: dict[str, Any] | None,
    ) -> tuple[list[str], float]:
        if not self.terms:
            return [], 0.0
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
        return matched, score

    def match(
        self,
        name: str | None,
        description: str | None,
        characteristics: dict[str, Any] | None = None,
    ) -> KeywordMatch:
        # Ordered lemma sequences per field with field weights.
        name_text = name or ""
        description_text = description or ""
        characteristics_text = _characteristics_text(characteristics or {})
        fields: list[tuple[list[str], float]] = [
            (_phrase_lemmas(name_text), _NAME_WEIGHT),
            (_phrase_lemmas(description_text), _TEXT_WEIGHT),
            (_phrase_lemmas(characteristics_text), _TEXT_WEIGHT),
        ]
        raw_fields = [
            _raw_phrase_tokens(name_text),
            _raw_phrase_tokens(description_text),
            _raw_phrase_tokens(characteristics_text),
        ]
        name_lemmas = fields[0][0]

        keywords: list[str] = []
        seen: set[str] = set()

        def add_keyword(value: str) -> None:
            if value not in seen:
                seen.add(value)
                keywords.append(value)

        score = 0.0
        base_matched = False

        # 1. Priority phrases (алюминиевая лента, алюминиевая лента АД31, ...).
        for term, sequence, weight in self._priority_phrases:
            hit_weights = [
                field_weight
                for field_lemmas, field_weight in fields
                if _match_sequence(field_lemmas, sequence)
            ]
            if hit_weights:
                add_keyword(term)
                score += weight * sum(hit_weights)
                base_matched = True

        # 2. Composition fallback: material AND product anywhere in the item.
        if not base_matched and self._material_terms and self._product_terms:
            material_hits = [
                term
                for term, sequence in self._material_terms
                if any(_match_sequence(field_lemmas, sequence) for field_lemmas, _ in fields)
            ]
            product_hits = [
                term
                for term, sequence in self._product_terms
                if any(_match_sequence(field_lemmas, sequence) for field_lemmas, _ in fields)
            ]
            if material_hits and product_hits:
                for term in material_hits:
                    add_keyword(term)
                for term in product_hits:
                    add_keyword(term)
                name_has_material = any(
                    _match_sequence(name_lemmas, sequence) for _, sequence in self._material_terms
                )
                name_has_product = any(
                    _match_sequence(name_lemmas, sequence) for _, sequence in self._product_terms
                )
                name_multiplier = _NAME_WEIGHT if name_has_material and name_has_product else 1.0
                score += self._material_product_weight * name_multiplier
                base_matched = True

        # 3. Legacy flat terms always work as before (OR over configured terms).
        legacy_keywords, legacy_score = self._legacy_match(name, description, characteristics)
        if legacy_keywords:
            for term in legacy_keywords:
                add_keyword(term)
            score += legacy_score
            base_matched = True

        # 4. Boosts only add weight to an already matched item.
        if base_matched:
            boost_hits: list[str] = []
            for term, sequence, is_code in self._boost_terms:
                if is_code:
                    matched = any(
                        self._boost_matches(field_tokens, sequence)
                        for field_tokens in raw_fields
                    )
                else:
                    matched = any(
                        self._boost_matches(field_lemmas, sequence)
                        for field_lemmas, _ in fields
                    )
                if matched:
                    boost_hits.append(term)
                    add_keyword(term)
            score += self._boost_weight * len(boost_hits)

        if not base_matched:
            return KeywordMatch(keywords=[], score=0.0)
        return KeywordMatch(keywords=keywords, score=round(score, 4))
