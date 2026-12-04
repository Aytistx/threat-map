from __future__ import annotations

import pytest

from threatmap.adapters import at_bmeia
from threatmap.core.models import LevelReading
from threatmap.core.normalize import normalize_at

from .conftest import FIXTURES, NOW


@pytest.mark.parametrize(
    ("stufe", "regional", "rest", "expected"),
    [
        (1, False, None, LevelReading(0)),
        (4, False, None, LevelReading(3)),
        (4, True, 2, LevelReading(1, partial_level=3, has_partial=True)),
        # Без «остальной страны» — на ступень ниже (эвристика)
        (3, True, None, LevelReading(1, partial_level=2, has_partial=True)),
        (None, False, None, LevelReading(None)),
        (7, False, None, LevelReading(None)),
    ],
)
def test_normalize_at(
    stufe: int | None, regional: bool, rest: int | None, expected: LevelReading
) -> None:
    assert normalize_at(stufe, regional=regional, rest=rest) == expected


def _page(slug: str) -> str:
    return (FIXTURES / "at" / f"{slug}.html").read_text("utf-8")


def test_index_has_iso_codes() -> None:
    index = at_bmeia.parse_index(_page("a_z"))
    assert len(index) >= 195
    assert index["aegypten"] == "EG" and index["taiwan-chinesisches-taipei"] == "TW"
    assert index["us-virgin-islands"] == "VI"


def test_parse_country_pages() -> None:
    index = {"ukraine": "UA", "aegypten": "EG", "frankreich": "FR", "peru": "PE"}
    pages: dict[str, str | None] = {s: _page(s) for s in ("ukraine", "aegypten", "frankreich")}
    pages["peru"] = None
    result = at_bmeia.parse(index, pages=pages, fetched_at=NOW)
    by = {a.country: a for a in result.advisories}
    assert by["UA"].reading == LevelReading(3)
    assert by["EG"].reading == LevelReading(1, partial_level=3, has_partial=True)
    assert by["FR"].reading == LevelReading(1)
    assert by["FR"].excerpt.startswith("Sicherheitsrisiko (Sicherheitsstufe 2) im ganzen Land")
    # Не загрузилась страница — ошибка в журнале, а не «спокойная» страна
    assert "PE" not in by and any("peru" in e for e in result.errors)


def test_empty_index_is_failure() -> None:
    with pytest.raises(ValueError):
        at_bmeia.parse_index("<html></html>")


def test_two_pages_for_one_country_are_merged() -> None:
    page = _page("frankreich")
    result = at_bmeia.parse(
        {"usa": "US", "usa-hawaii": "US"}, pages={"usa": page, "usa-hawaii": page}, fetched_at=NOW
    )
    assert [a.country for a in result.advisories] == ["US"]
