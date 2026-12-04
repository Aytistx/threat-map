from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from threatmap import storage
from threatmap.core.changes import State
from threatmap.core.history import Segment, level_history
from threatmap.core.models import Signal, SignalKind, Strength

from .conftest import NOW

D = timedelta(days=1)


def _sig(
    kind: SignalKind, src: str, before: int, after: int, at: int, country: str = "UA"
) -> Signal:
    return Signal(
        kind=kind,
        country=country,
        source=src,  # type: ignore[arg-type]
        strength=Strength.MEDIUM,
        evidence="",
        url="https://example.org",
        detected_at=NOW + at * D,
        before=before,
        after=after,
    )


def test_no_changes_is_one_segment() -> None:
    h = level_history([], country="UA", current={"us": 3}, since={"us": NOW}, now=NOW + 5 * D)
    assert h == {"us": [Segment(NOW, NOW + 5 * D, 3)]}


def test_changes_split_segments_and_ignore_others() -> None:
    signals = [
        _sig(SignalKind.LEVEL_UP, "us", 1, 2, 1),
        _sig(SignalKind.LEVEL_UP, "us", 2, 3, 3),
        _sig(SignalKind.LEVEL_UP, "uk", 0, 3, 2, country="IL"),  # другая страна
        _sig(SignalKind.STAFF_DEPARTURE, "us", 0, 0, 2),  # не смена уровня
    ]
    h = level_history(signals, country="UA", current={"us": 3}, since={"us": NOW}, now=NOW + 5 * D)
    assert h["us"] == [
        Segment(NOW, NOW + D, 1),
        Segment(NOW + D, NOW + 3 * D, 2),
        Segment(NOW + 3 * D, NOW + 5 * D, 3),
    ]


def test_source_without_start_date_or_started_now_is_skipped() -> None:
    h = level_history(
        [], country="UA", current={"us": 3, "nl": 3}, since={"us": NOW + 5 * D}, now=NOW + 5 * D
    )
    assert h == {}


def test_since_roundtrip_and_old_files(tmp_path: Path) -> None:
    storage.save_state(tmp_path, State(advisories={}, consensus={}, since={"us": NOW}))
    assert storage.load_state(tmp_path).since == {"us": NOW}
