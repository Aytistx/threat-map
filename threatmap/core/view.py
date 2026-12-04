"""Сборка представления страны из advisories всех источников (чисто, без I/O)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from threatmap.core.models import Advisory, SourceId
from threatmap.core.scoring import MIN_SOURCES_DEFAULT, Score, disagreement, score

# Порядок источников в карточке; Израиль — отдельный слой, в балл не идёт
SCORED_SOURCES: tuple[SourceId, ...] = ("us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp")


@dataclass(frozen=True, slots=True)
class CountryView:
    country: str
    score: Score
    has_partial: bool
    advisories: tuple[Advisory, ...]
    spread: int | None = None  # разброс оценок МИДов (эвристика, см. scoring.disagreement)


def worst_level(adv: Advisory) -> int | None:
    """Самый строгий уровень источника: по всей стране или по её части."""
    lvl, part = adv.reading.level, adv.reading.partial_level
    if lvl is None:
        return None
    return max(lvl, part) if part is not None else lvl


def build_views(
    advisories: Iterable[Advisory], *, min_sources: int = MIN_SOURCES_DEFAULT
) -> dict[str, CountryView]:
    by_country: dict[str, dict[SourceId, Advisory]] = defaultdict(dict)
    for adv in advisories:
        if adv.source not in SCORED_SOURCES:
            continue
        if adv.source in by_country[adv.country]:
            # Адаптер обязан слить дубли сам; молча перезаписывать нельзя
            raise ValueError(f"дубль {adv.source} для {adv.country}")
        by_country[adv.country][adv.source] = adv
    views: dict[str, CountryView] = {}
    for country in sorted(by_country):
        per_source = by_country[country]
        ordered = tuple(per_source[s] for s in SCORED_SOURCES if s in per_source)
        views[country] = CountryView(
            country=country,
            score=score([a.reading.level for a in ordered], min_sources=min_sources),
            has_partial=any(a.reading.has_partial for a in ordered),
            advisories=ordered,
            spread=disagreement([worst_level(a) for a in ordered]),
        )
    return views
