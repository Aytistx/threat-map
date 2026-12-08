from __future__ import annotations

import json
from typing import Any

import pytest

from threatmap.core import districts
from threatmap.core.models import RegionNote as N

from .conftest import ROOT

RAW: dict[str, Any] = {
    "checked": "2026-12-08",
    "countries": {
        "TR": [
            {
                "src": "uk",
                "match": "FCDO advises against all travel to within 10km",
                "provinces": {"TR-31": "part", "TR-79": "part"},
            },
            {"src": "nl", "match": "Kleurcode oranje", "provinces": {"TR-73": "full"}},
            {
                "src": "nl",
                "match": "De kleurcode van het reisadvies is rood",
                "provinces": {"TR-73": "part"},
            },
            {"src": "at", "match": "Hohes Sicherheitsrisiko", "skip": "города не перечислены"},
        ]
    },
}
RULES = districts.rules_from_config(RAW)["TR"]
UK = N(3, "FCDO advises against all travel to within 10km of the border with Syria…")
NL_RED = N(3, "De kleurcode van het reisadvies is rood voor het grensgebied met Syrië.")
NL_ORANGE = N(2, "Kleurcode oranje geldt voor de provincies Şırnak en Hakkari.")
AT = N(2, "Hohes Sicherheitsrisiko (Sicherheitsstufe 3 von 4) in den Ballungszentren.")


def test_provinces_get_strictest_level_and_scope() -> None:
    doc = districts.build(RULES, {"uk": [UK], "nl": [NL_RED, NL_ORANGE], "at": [AT]})
    assert doc["stale"] == []
    p = doc["provinces"]
    assert set(p) == {"TR-31", "TR-79", "TR-73"}
    assert p["TR-31"] == {"level": 3, "part": True, "by": [{"src": "uk", "level": 3, "part": True}]}
    # Ширнак: красная полоса (часть) строже оранжевой провинции целиком — итог «3, часть»,
    # отметка NL одна, а не две
    assert p["TR-73"]["level"] == 3 and p["TR-73"]["part"] is True
    assert p["TR-73"]["by"] == [{"src": "nl", "level": 3, "part": True}]


def test_level_comes_from_current_phrase_not_rule() -> None:
    doc = districts.build(RULES, {"uk": [N(2, UK.text)], "nl": [NL_RED, NL_ORANGE], "at": [AT]})
    assert doc["provinces"]["TR-31"]["level"] == 2


def test_new_or_missing_phrase_makes_source_stale() -> None:
    new_phrase = N(3, "FCDO advises against all travel to Hakkari province.")
    doc = districts.build(RULES, {"uk": [UK, new_phrase], "nl": [NL_RED], "at": [AT]})
    # UK: фраза без правила; NL: правило «оранжевой» фразы осталось без фразы
    assert doc["stale"] == ["nl", "uk"]
    assert doc["provinces"] == {}


def test_failed_source_is_absent_not_stale() -> None:
    doc = districts.build(RULES, {"uk": [UK]})
    assert doc["stale"] == []
    assert set(doc["provinces"]) == {"TR-31", "TR-79"}


@pytest.mark.parametrize(
    "item",
    [
        {"src": "uk", "match": "x"},  # ни provinces, ни skip
        {"src": "uk", "match": "x", "provinces": {"EG-SIN": "full"}},  # чужая страна
        {"src": "uk", "match": "x", "provinces": {"TR-31": "half"}},
        {"src": "uk", "match": "x", "provinces": {"TR-31": "full"}, "skip": "?"},
    ],
)
def test_bad_config_raises(item: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        districts.rules_from_config({"countries": {"TR": [item]}})


def test_real_config_matches_province_files() -> None:
    raw = json.loads((ROOT / "config" / "districts.json").read_text(encoding="utf-8"))
    rules = districts.rules_from_config(raw)
    for iso, items in rules.items():
        geo = json.loads((ROOT / "site" / "data" / "admin1" / f"{iso}.geojson").read_text("utf-8"))
        codes = {f["properties"]["code"] for f in geo["features"]}
        for rule in items:
            assert set(rule.provinces) <= codes, (iso, rule.match, set(rule.provinces) - codes)
        # Одно начало фразы на источник — иначе фраза совпала бы с двумя правилами
        keys = [(r.src, r.match.casefold()) for r in items]
        assert len(keys) == len(set(keys)), iso
