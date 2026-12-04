"""История уровней страны по каждому МИДу — отрезки «с … по … уровень N» (чисто, без I/O).

Строится из сигналов смены уровня (level_up/level_down: before → after) и текущих
уровней: последний отрезок — текущий уровень до «сейчас», каждый сигнал закрывает
предыдущий отрезок. До первого сигнала уровень — его «before». Раньше даты, с
которой мы ведём источник, данных нет — этот отрезок не рисуем.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime

from threatmap.core.models import Signal, SignalKind

_LEVEL_KINDS = frozenset({SignalKind.LEVEL_UP, SignalKind.LEVEL_DOWN})


@dataclass(frozen=True, slots=True)
class Segment:
    start: datetime
    end: datetime
    level: int | None


def level_history(
    signals: Iterable[Signal],
    *,
    country: str,
    current: Mapping[str, int | None],
    since: Mapping[str, datetime],
    now: datetime,
) -> dict[str, list[Segment]]:
    """{источник: отрезки по времени} для источников с текущим уровнем и известной датой начала."""
    events: dict[str, list[Signal]] = {}
    for sig in signals:
        if sig.country == country and sig.kind in _LEVEL_KINDS and sig.source is not None:
            events.setdefault(sig.source, []).append(sig)
    history: dict[str, list[Segment]] = {}
    for src, level in current.items():
        start = since.get(src)
        if start is None or start >= now:
            continue
        own = sorted(
            (s for s in events.get(src, []) if start <= s.detected_at <= now),
            key=lambda s: s.detected_at,
        )
        segments: list[Segment] = []
        cursor, cursor_level = start, own[0].before if own else level
        for sig in own:
            if sig.detected_at > cursor:
                segments.append(Segment(cursor, sig.detected_at, cursor_level))
            cursor, cursor_level = sig.detected_at, sig.after
        segments.append(Segment(cursor, now, level))
        history[src] = segments
    return history
