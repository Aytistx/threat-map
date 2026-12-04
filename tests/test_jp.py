from __future__ import annotations

import re
from typing import Any

import pytest

from threatmap.adapters import jp_mofa
from threatmap.core.models import LevelReading
from threatmap.core.normalize import normalize_jp

from .conftest import FIXTURES, NOW


@pytest.mark.parametrize(
    ("flags", "nationwide", "expected"),
    [
        ([], None, LevelReading(0)),
        ([4], 4, LevelReading(3)),
        # Только районы с уровнями 2–3, «全土» нет — страна в целом 0
        ([2, 3], None, LevelReading(0, partial_level=3, has_partial=True)),
        ([1, 2], 1, LevelReading(1, partial_level=2, has_partial=True)),
        ([5], None, LevelReading(None)),
    ],
)
def test_normalize_jp(flags: list[int], nationwide: int | None, expected: LevelReading) -> None:
    assert normalize_jp(flags, nationwide=nationwide) == expected


def _files() -> dict[str, str | None]:
    return {c: (FIXTURES / "jp" / f"{c}L.xml").read_text("utf-8") for c in ("0380", "0066", "0091")}


def test_parse_fixtures(countries_cfg: dict[str, Any]) -> None:
    result = jp_mofa.parse(_files(), code_to_iso2=countries_cfg["jp_code_to_iso2"], fetched_at=NOW)
    by = {a.country: a for a in result.advisories}
    assert not result.errors
    assert by["UA"].reading == LevelReading(3)
    assert by["TH"].reading == LevelReading(0, partial_level=3, has_partial=True)
    assert by["UA"].excerpt.startswith("ウクライナ全土")
    assert by["UA"].url.endswith("pchazardspecificinfo_2026T008.html")


def test_missing_file_is_logged(countries_cfg: dict[str, Any]) -> None:
    result = jp_mofa.parse(
        {"0380": None}, code_to_iso2=countries_cfg["jp_code_to_iso2"], fetched_at=NOW
    )
    assert not result.advisories and result.errors


def test_code_table_is_complete_and_valid(countries_cfg: dict[str, Any]) -> None:
    table = countries_cfg["jp_code_to_iso2"]
    assert len(table) == 207
    assert all(re.fullmatch(r"\d{4}", k) and re.fullmatch(r"[A-Z]{2}", v) for k, v in table.items())
    # Выборочная сверка с country.xlsx МИД Японии
    assert (table["0380"], table["0066"], table["9007"], table["0886"]) == ("UA", "TH", "RU", "TW")
