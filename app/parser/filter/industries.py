from dataclasses import dataclass
from typing import Any

from app.parser.filter.keywords import (
    characteristics_text,
    match_sequence,
    phrase_lemmas,
)


@dataclass(frozen=True, slots=True)
class IndustryRule:
    id: int
    parent_id: int | None
    name: str
    keywords: tuple[str, ...]


class IndustryClassifier:
    """Matches extracted items against industry keyword dictionaries."""

    def __init__(self, rules: list[IndustryRule]) -> None:
        self._parent_map = {rule.id: rule.parent_id for rule in rules}
        self._rules: list[tuple[IndustryRule, list[list[str]]]] = []
        for rule in rules:
            sequences: list[list[str]] = []
            for raw in rule.keywords:
                term = raw.strip()
                if not term:
                    continue
                sequence = phrase_lemmas(term)
                if sequence:
                    sequences.append(sequence)
            if sequences:
                self._rules.append((rule, sequences))

    def _depth(self, industry_id: int) -> int:
        depth = 0
        seen = {industry_id}
        current = self._parent_map.get(industry_id)
        while current is not None and current not in seen:
            depth += 1
            seen.add(current)
            current = self._parent_map.get(current)
        return depth

    def _is_ancestor(self, ancestor_id: int, node_id: int) -> bool:
        seen = {node_id}
        current = self._parent_map.get(node_id)
        while current is not None and current not in seen:
            if current == ancestor_id:
                return True
            seen.add(current)
            current = self._parent_map.get(current)
        return False

    def match(
        self,
        name: str | None,
        description: str | None,
        characteristics: dict[str, Any] | None = None,
        *,
        limit: int = 5,
    ) -> list[int]:
        fields = [
            phrase_lemmas(name or ""),
            phrase_lemmas(description or ""),
            phrase_lemmas(characteristics_text(characteristics or {})),
        ]
        scored: list[tuple[int, int, int]] = []
        for rule, sequences in self._rules:
            hits = sum(
                1
                for sequence in sequences
                if any(match_sequence(field, sequence) for field in fields)
            )
            if hits:
                scored.append((rule.id, hits, self._depth(rule.id)))
        if not scored:
            return []
        best_hits = max(hits for _, hits, _ in scored)
        top = [entry for entry in scored if entry[1] == best_hits]
        top_ids = {entry[0] for entry in top}
        filtered = [
            entry
            for entry in top
            if not any(
                self._is_ancestor(entry[0], other) for other in top_ids if other != entry[0]
            )
        ]
        filtered.sort(key=lambda entry: (-entry[2], -entry[1], entry[0]))
        return [entry[0] for entry in filtered[:limit]]
