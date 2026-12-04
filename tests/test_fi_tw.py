from __future__ import annotations

from typing import Any

import pytest

from threatmap.adapters import fi_um, tw_boca
from threatmap.core.models import LevelReading
from threatmap.core.normalize import normalize_fi, normalize_tw

from .conftest import FIXTURES, NOW


@pytest.mark.parametrize(
    ("phrase", "level"),
    [
        ("Noudata tavanomaista varovaisuutta", 0),
        ("Noudata  erityistä varovaisuutta", 1),
        ("Vältä tarpeetonta matkustamista", 2),
        ("Vältä kaikkea matkustamista", 3),
        ("Poistu välittömästi maasta", 3),
        ("", None),
        ("Jotain uutta", None),
    ],
)
def test_normalize_fi(phrase: str, level: int | None) -> None:
    assert normalize_fi(phrase) == LevelReading(level)


@pytest.mark.parametrize(
    ("whole", "regions", "expected"),
    [
        ("yellow", [], LevelReading(1)),
        ("yellow", ["orange"], LevelReading(1, partial_level=2, has_partial=True)),
        ("red", ["orange"], LevelReading(3)),
        (None, ["red", "orange"], LevelReading(2, partial_level=3, has_partial=True)),
        ("purple", [], LevelReading(None)),
        (None, [], LevelReading(None)),
    ],
)
def test_normalize_tw(whole: str | None, regions: list[str], expected: LevelReading) -> None:
    assert normalize_tw(whole, regions) == expected


def test_fi_fixture() -> None:
    result = fi_um.parse((FIXTURES / "fi" / "list.html").read_text("utf-8"), fetched_at=NOW)
    by = {a.country: a for a in result.advisories}
    assert len(by) >= 150 and not result.errors
    assert by["UA"].reading == LevelReading(3)
    assert by["YE"].reading == LevelReading(3)
    assert by["DZ"].reading == LevelReading(1)
    assert by["DZ"].url == "https://um.fi/matkustustiedote/-/c/DZ"
    assert by["DZ"].published_at is not None


def test_tw_fixture(countries_cfg: dict[str, Any]) -> None:
    result = tw_boca.parse(
        (FIXTURES / "tw" / "list.html").read_text("utf-8"),
        name_to_iso2=countries_cfg["en_name_to_iso2"],
        fetched_at=NOW,
    )
    by = {a.country: a for a in result.advisories}
    assert len(by) >= 210 and not result.errors
    assert by["UA"].reading == LevelReading(3)
    # Таиланд целиком «жёлтый», приграничные провинции — «оранжевые»
    assert by["TH"].reading == LevelReading(1, partial_level=2, has_partial=True)
    assert by["TH"].url.startswith("https://www.boca.gov.tw/")


@pytest.mark.parametrize("page", ["", "<table></table>"])
def test_empty_pages_are_source_failures(page: str) -> None:
    with pytest.raises(ValueError):
        fi_um.parse(page, fetched_at=NOW)
    with pytest.raises(ValueError):
        tw_boca.parse(page, name_to_iso2={}, fetched_at=NOW)
