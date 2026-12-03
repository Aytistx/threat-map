"""Сводный уровень страны. ЭВРИСТИКА: медиана, а не максимум — один нервный МИД не красит страну."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

# Уровень «только необходимые поездки» и выше считается тревожным для agreement
ALARM_LEVEL = 2
MIN_SOURCES_DEFAULT = 2


@dataclass(frozen=True, slots=True)
class Score:
    consensus_level: int | None  # None = мало данных
    max_level: int | None
    alarmed: int  # сколько источников >= ALARM_LEVEL
    known: int  # сколько источников с распознанным уровнем


def median_round_up(levels: Sequence[int]) -> int:
    """Медиана; при чётном числе — округление вверх (осторожнее недооценки)."""
    if not levels:
        raise ValueError("пустой список уровней")
    ordered = sorted(levels)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    low, high = ordered[mid - 1], ordered[mid]
    return -(-(low + high) // 2)


def score(levels: Sequence[int | None], *, min_sources: int = MIN_SOURCES_DEFAULT) -> Score:
    known = [lvl for lvl in levels if lvl is not None]
    if not known:
        return Score(consensus_level=None, max_level=None, alarmed=0, known=0)
    consensus = median_round_up(known) if len(known) >= min_sources else None
    return Score(
        consensus_level=consensus,
        max_level=max(known),
        alarmed=sum(1 for lvl in known if lvl >= ALARM_LEVEL),
        known=len(known),
    )
