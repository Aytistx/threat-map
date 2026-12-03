"""Приведение уровней каждого источника к общей шкале 0..3.

Соответствие шкал разных МИДов — эвристика (см. ТЗ). Принцип строгости:
непонятный вход даёт level=None, а не 0 — «не распознали» не равно «спокойно».

Великобритания и Германия структурно не различают уровни 0 и 1: без
предупреждений у них всегда 0. Это известное смещение, его видно в UI рядом
с исходными уровнями.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from threatmap.core.models import MAX_LEVEL, MIN_LEVEL, LevelReading

_US_LEVEL_RE = re.compile(r"\bLevel\s+([1-4])\b", re.IGNORECASE)

# details.alert_status из GOV.UK Content API: (уровень, только часть страны)
_UK_ALERT_STATUS: dict[str, tuple[int, bool]] = {
    "avoid_all_travel_to_whole_country": (3, False),
    "avoid_all_but_essential_travel_to_whole_country": (2, False),
    "avoid_all_travel_to_parts": (3, True),
    "avoid_all_but_essential_travel_to_parts": (2, True),
}


def _combine(whole: int, parts: int | None) -> LevelReading:
    # Региональное предупреждение не ниже общего ничего не добавляет к картине
    if parts is None or parts <= whole:
        return LevelReading(level=whole)
    return LevelReading(level=whole, partial_level=parts, has_partial=True)


def normalize_us(title: str) -> LevelReading:
    """Госдеп: «Level N: …» в заголовке, N=1..4 → 0..3."""
    match = _US_LEVEL_RE.search(title)
    if match is None:
        return LevelReading(level=None)
    return LevelReading(level=int(match.group(1)) - 1)


def normalize_uk(alert_status: Sequence[str]) -> LevelReading:
    """FCDO: список кодов alert_status; пустой список = предупреждений нет."""
    # str — тоже Sequence[str]; без проверки строка разобралась бы посимвольно
    if isinstance(alert_status, str):
        raise TypeError("alert_status должен быть списком кодов, а не строкой")
    whole = MIN_LEVEL
    parts: int | None = None
    for status in alert_status:
        mapped = _UK_ALERT_STATUS.get(status)
        if mapped is None:
            return LevelReading(level=None)
        level, is_partial = mapped
        if is_partial:
            parts = level if parts is None else max(parts, level)
        else:
            whole = max(whole, level)
    return _combine(whole, parts)


def normalize_de(
    *,
    warning: bool,
    partial_warning: bool,
    situation_warning: bool,
    situation_part_warning: bool,
) -> LevelReading:
    """Auswärtiges Amt: четыре флага из /opendata/travelwarning.

    warning — Reisewarnung (3), situationWarning — «von Reisen wird abgeraten» (2);
    *Part*-варианты — то же для части страны. Семантику флагов сверить с
    текстами на фикстурах до релиза.
    """
    if warning:
        whole = MAX_LEVEL
    elif situation_warning:
        whole = 2
    else:
        whole = MIN_LEVEL
    if partial_warning:
        parts: int | None = MAX_LEVEL
    elif situation_part_warning:
        parts = 2
    else:
        parts = None
    return _combine(whole, parts)


def normalize_ca(advisory_state: object, *, has_regional_advisory: bool) -> LevelReading:
    """Канада: advisory-state уже 0..3; уровень региональных в индексе не указан."""
    if (
        isinstance(advisory_state, bool)
        or not isinstance(advisory_state, int)
        or not MIN_LEVEL <= advisory_state <= MAX_LEVEL
    ):
        return LevelReading(level=None)
    # При максимальном общем уровне регионам некуда быть выше
    has_partial = has_regional_advisory and advisory_state < MAX_LEVEL
    return LevelReading(level=advisory_state, has_partial=has_partial)
