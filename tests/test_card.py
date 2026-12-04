from __future__ import annotations

import pytest

from threatmap.core.card import SourceCardState as S
from threatmap.core.card import source_card_state
from threatmap.core.models import LevelReading as R


@pytest.mark.parametrize(
    ("reading", "ok", "expected"),
    [
        (R(0), True, S.NO_RISKS),
        (R(1), True, S.RISKS),
        (R(3), True, S.RISKS),
        # уровень 0 с регионом — не «рисков нет»: должна остаться штриховка и текст региона
        (R(0, 3, True), True, S.RISKS),
        (R(0, None, True), True, S.RISKS),
        (R(None), True, S.UNRECOGNIZED),
        (None, True, S.NOT_COVERED),
        (None, False, S.STALE),
        (R(0), False, S.STALE),
    ],
)
def test_source_card_state(reading: R | None, ok: bool, expected: S) -> None:
    assert source_card_state(reading, source_ok=ok) is expected


def test_countries_doc_marks_states_and_missing_sources() -> None:
    from threatmap.core.view import build_views
    from threatmap.output import countries_doc

    from .conftest import NOW
    from .test_merge_view import adv

    views = build_views([adv("us", "EE", R(0)), adv("uk", "EE", R(0)), adv("ca", "EE", R(1))])
    doc = countries_doc(views, built_at=NOW, source_ok={"us": True, "uk": True, "de": False})
    ee = doc["countries"]["EE"]
    assert [s["state"] for s in ee["sources"]] == ["no_risks", "no_risks", "risks"]
    # de упал в этом запуске → «недоступен», а не «не покрывает страну»
    assert ee["missing"] == [
        {"src": "de", "state": "stale"},
        {"src": "nl", "state": "not_covered"},
        {"src": "nz", "state": "not_covered"},
        {"src": "fi", "state": "not_covered"},
        {"src": "tw", "state": "not_covered"},
        {"src": "at", "state": "not_covered"},
        {"src": "jp", "state": "not_covered"},
    ]


def test_missing_defaults_to_not_covered_without_run_status() -> None:
    from threatmap.core.view import build_views
    from threatmap.output import countries_doc

    from .conftest import NOW
    from .test_merge_view import adv

    doc = countries_doc(build_views([adv("us", "EE", R(0)), adv("uk", "EE", R(0))]), built_at=NOW)
    assert {m["state"] for m in doc["countries"]["EE"]["missing"]} == {"not_covered"}
