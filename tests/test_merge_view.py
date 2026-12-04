from __future__ import annotations

import pytest

from threatmap.adapters.common import merge_by_country
from threatmap.core.models import Advisory, LevelReading, SourceId
from threatmap.core.normalize import merge_readings, normalize_de
from threatmap.core.view import build_views

from .conftest import NOW

R = LevelReading


def adv(source: SourceId, country: str, reading: LevelReading, **kw: object) -> Advisory:
    fields: dict[str, object] = {
        "source": source,
        "country": country,
        "raw_level": str(reading.level),
        "reading": reading,
        "text": f"{source}{country}{reading.level}",
        "text_hash": "0" * 64,
        "url": f"https://example.org/{source}/{reading.level}",
        "published_at": None,
        "fetched_at": NOW,
    }
    fields.update(kw)
    return Advisory(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("readings", "expected"),
    [
        ([R(3), R(2)], R(2, 3, True)),
        ([R(1), R(1)], R(1)),
        ([R(0, 3, True), R(1)], R(0, 3, True)),
        ([R(1, None, True), R(1)], R(1, None, True)),
        ([R(None), R(2)], R(2)),
        ([R(None), R(None, None, True)], R(None, None, True)),
    ],
)
def test_merge_readings(readings: list[LevelReading], expected: LevelReading) -> None:
    assert merge_readings(readings) == expected


def test_merge_by_country_keeps_most_severe_link_first() -> None:
    merged = merge_by_country(
        [
            adv("us", "PS", R(2), excerpt="West Bank", reason_tags=("terrorism",)),
            adv("us", "PS", R(3), excerpt="Gaza", reason_tags=("health", "terrorism")),
            adv("us", "MX", R(1)),
        ]
    )
    assert [a.country for a in merged] == ["MX", "PS"]
    ps = merged[1]
    assert ps.reading == R(2, 3, True)
    assert ps.url.endswith("/3")
    assert ps.excerpt == "Gaza | West Bank"
    assert ps.reason_tags == ("terrorism", "health")


def test_normalize_de_text_partial_advice() -> None:
    flags = {
        "warning": False,
        "partial_warning": False,
        "situation_warning": False,
        "situation_part_warning": False,
    }
    assert normalize_de(**flags, text_partial_advice=True) == R(0, 2, True)
    # Флаг частичной Reisewarnung сильнее текстовой эвристики
    assert normalize_de(**(flags | {"partial_warning": True}), text_partial_advice=True) == R(
        0, 3, True
    )


def test_build_views() -> None:
    views = build_views(
        [
            adv("ca", "UA", R(3)),
            adv("us", "UA", R(3)),
            adv("de", "UA", R(3)),
            adv("us", "MX", R(1)),
            adv("de", "MX", R(0, 2, True)),
            adv("il_nsc", "MX", R(3)),
            adv("us", "TO", R(0)),
        ]
    )
    assert views["UA"].score.consensus_level == 3
    assert [a.source for a in views["UA"].advisories] == ["us", "de", "ca"]
    assert views["MX"].score.consensus_level == 1
    assert views["MX"].has_partial
    assert len(views["MX"].advisories) == 2  # Израиль в балл не идёт
    assert views["TO"].score.consensus_level is None


def test_build_views_rejects_duplicates() -> None:
    with pytest.raises(ValueError):
        build_views([adv("us", "UA", R(3)), adv("us", "UA", R(2))])


def test_spread_uses_strictest_level_including_regions() -> None:
    views = build_views(
        [
            adv("us", "UA", LevelReading(3)),
            # Только регионы «не ехать» — это не спор с США, а та же оценка опасных районов
            adv("uk", "UA", LevelReading(0, partial_level=3, has_partial=True)),
            adv("us", "AE", LevelReading(0)),
            adv("de", "AE", LevelReading(2)),
            adv("us", "FR", LevelReading(1)),
        ]
    )
    assert views["UA"].spread == 0
    assert views["AE"].spread == 2
    assert views["FR"].spread is None
