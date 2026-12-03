"""Состояние блока источника в карточке страны (чисто, без I/O).

Пустой блок без пояснений читается как «данных нет», хотя чаще всего источник
просто не видит особых рисков. Поэтому различаем, почему блоку нечего показать.
"""

from __future__ import annotations

from enum import StrEnum

from threatmap.core.models import LevelReading


class SourceCardState(StrEnum):
    RISKS = "risks"  # есть уровень выше обычного или региональные оговорки
    NO_RISKS = "no_risks"  # уровень 0 без оговорок: данные есть, рисков не выделено
    UNRECOGNIZED = "unrecognized"  # источник ответил, но уровень не распознан
    NOT_COVERED = "not_covered"  # источник не публикует оценку по стране
    STALE = "stale"  # источник в этом запуске недоступен


def source_card_state(reading: LevelReading | None, *, source_ok: bool) -> SourceCardState:
    # Недоступность источника важнее отсутствия страны: при падении мы не знаем,
    # покрывает ли он её вообще
    if not source_ok:
        return SourceCardState.STALE
    if reading is None:
        return SourceCardState.NOT_COVERED
    if reading.level is None:
        return SourceCardState.UNRECOGNIZED
    # Региональное предупреждение при общем уровне 0 — это риск, а не «всё спокойно»
    if reading.level == 0 and not reading.has_partial:
        return SourceCardState.NO_RISKS
    return SourceCardState.RISKS
