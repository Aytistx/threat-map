from __future__ import annotations

from typing import Any

import pytest

from threatmap.adapters import nl_bz, nz_mfat
from threatmap.core.models import LevelReading
from threatmap.core.normalize import normalize_nl, normalize_nz

from .conftest import FIXTURES, NOW, load


@pytest.mark.parametrize(
    ("whole", "colors", "expected"),
    [
        (None, ["groen"], LevelReading(0)),
        (None, ["rood"], LevelReading(3)),
        # Без явного общего цвета: мягчайший — на всю страну, строжайший — регионы
        (None, ["rood", "geel"], LevelReading(1, partial_level=3, has_partial=True)),
        # «… is rood (behalve …)»: исключения мягче — регионального уровня нет
        ("rood", ["rood", "oranje"], LevelReading(3)),
        ("groen", ["rood", "geel", "groen"], LevelReading(0, partial_level=3, has_partial=True)),
        (None, [], LevelReading(None)),
        (None, ["paars"], LevelReading(None)),
    ],
)
def test_normalize_nl(whole: str | None, colors: list[str], expected: LevelReading) -> None:
    assert normalize_nl(whole, colors) == expected


def test_normalize_nl_rejects_plain_string() -> None:
    with pytest.raises(TypeError):
        normalize_nl(None, "rood")


@pytest.mark.parametrize(
    ("level", "higher", "expected"),
    [
        ("low", False, LevelReading(0)),
        ("medium", True, LevelReading(1, has_partial=True)),
        ("avoid", True, LevelReading(3)),  # выше «не ехать» регионам некуда
        ("normal", False, LevelReading(None)),  # «нет оценки» ≠ «обычные меры»
        (None, False, LevelReading(None)),
    ],
)
def test_normalize_nz(level: Any, higher: bool, expected: LevelReading) -> None:
    assert normalize_nz(level, higher_in_some_areas=higher) == expected


def test_nl_colors_from_intro_phrases() -> None:
    whole, colors = nl_bz.colors_from_intro(
        "De kleurcode van het reisadvies is rood voor de regio's Abchazië. "
        "Voor de rest van Georgië geldt kleurcode geel. U kunt erheen reizen."
    )
    assert (whole, colors) == ("geel", ["rood", "geel"])


def test_nl_parse_fixture(countries_cfg: dict[str, Any]) -> None:
    result = nl_bz.parse(
        load("nl/traveladvice_page0.json"),
        fetched_at=NOW,
        iso3_to_iso2=countries_cfg["iso3_to_iso2"],
    )
    assert len(result.advisories) >= 190 and not result.errors
    by = {a.country: a for a in result.advisories}
    assert by["UA"].reading == LevelReading(3)
    assert by["GE"].reading == LevelReading(1, partial_level=3, has_partial=True)
    assert by["SO"].reading == LevelReading(3)
    assert by["DE"].reading == LevelReading(0)
    assert by["UA"].excerpt.startswith("Rusland voert een oorlog")
    assert by["UA"].url.startswith("https://www.nederlandwereldwijd.nl/")


def test_nl_empty_response_is_source_failure() -> None:
    with pytest.raises(ValueError):
        nl_bz.parse([], fetched_at=NOW, iso3_to_iso2={})


def _nz_details() -> dict[str, str | None]:
    return {
        nz_mfat.BASE + "/destinations/" + slug: (FIXTURES / "nz" / f"{slug}.html").read_text(
            encoding="utf-8"
        )
        for slug in ("thailand", "ukraine")
    }


def test_nz_parse_fixture() -> None:
    index = nz_mfat.parse_index((FIXTURES / "nz" / "destinations.html").read_text("utf-8"))
    result = nz_mfat.parse(index, details=_nz_details(), fetched_at=NOW)
    by = {a.country: a for a in result.advisories}
    assert len(result.advisories) >= 140 and not result.errors
    # «No advice level at this time» — страна не покрыта, а не «спокойно»
    assert not any(a.reading.level is None for a in result.advisories)
    assert by["UA"].reading == LevelReading(3)
    assert by["TH"].reading == LevelReading(1, has_partial=True)
    assert "Thailand and Cambodia" in by["TH"].excerpt
    assert "armed_conflict" in by["TH"].reason_tags
    # Страница страны не загрузилась — уровень остаётся, выдержки нет
    assert by["FR"].reading == LevelReading(1) and by["FR"].excerpt == ""


def test_nz_index_without_data_is_failure() -> None:
    with pytest.raises(ValueError):
        nz_mfat.parse_index("<html></html>")
