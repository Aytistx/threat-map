from __future__ import annotations

from typing import Any

import pytest

from threatmap.adapters import ca_gac, de_aa, us_state
from threatmap.core.models import LevelReading as R

from .conftest import FIXTURES, NOW, load


def _us(cfg: dict[str, Any]) -> dict[str, Any]:
    result = us_state.parse(
        load("us/advisories.json"),
        fetched_at=NOW,
        iso3_to_iso2=cfg["iso3_to_iso2"],
        overrides=cfg["us_link_overrides"],
    )
    assert result.errors == ()
    return {a.country: a for a in result.advisories}


def test_us_levels_and_reasons(countries_cfg: dict[str, Any]) -> None:
    by = _us(countries_cfg)
    assert by["UA"].reading == R(3)
    assert by["UA"].raw_level == "Level 4: Do Not Travel"
    assert "armed_conflict" in by["UA"].reason_tags
    assert by["MX"].reason_tags == ("terrorism", "kidnapping", "crime")
    assert by["MX"].excerpt.startswith("Exercise increased caution in Mexico")
    assert by["MX"].url.startswith("https://travel.state.gov/")
    assert by["MX"].published_at is not None


def test_us_maps_special_codes(countries_cfg: dict[str, Any]) -> None:
    by = _us(countries_cfg)
    assert "XK" in by  # Kosovo: xks
    assert "DE" in by  # deu отсутствует в таблице немецкого МИДа
    assert by["PS"].reading == R(2, 3, True)  # Газа (4) + Западный берег (3)
    assert by["TO"].excerpt.startswith("Exercise normal precaution")  # не «Reissued…»
    assert "GP" not in by  # French West Indies сознательно пропущены


def test_us_unknown_link_is_error_not_level(countries_cfg: dict[str, Any]) -> None:
    raw = [{"Title": "X - Level 4: Do Not Travel", "Link": "https://x/unknown.html"}]
    result = us_state.parse(raw, fetched_at=NOW, iso3_to_iso2={}, overrides={})
    assert result.advisories == ()
    assert len(result.errors) == 1


@pytest.mark.parametrize("raw", [[], {}, None, "oops"])
def test_us_broken_response_raises(raw: Any) -> None:
    with pytest.raises(ValueError):
        us_state.parse(raw, fetched_at=NOW, iso3_to_iso2={}, overrides={})


def _de_details() -> dict[str, Any]:
    return {p.stem.split("_")[1]: load(f"de/{p.name}") for p in (FIXTURES / "de").glob("detail_*")}


def test_de_levels_links_and_excerpts() -> None:
    result = de_aa.parse(load("de/travelwarning.json"), details=_de_details(), fetched_at=NOW)
    assert result.errors == ()
    by = {a.country: a for a in result.advisories}
    assert by["UA"].reading == R(3)
    assert by["UA"].url == "https://www.auswaertiges-amt.de/de/service/laender/ukraine-node"
    assert by["UA"].excerpt.startswith("Vor Reisen in die Ukraine wird gewarnt.")
    assert by["TG"].reading == R(0, 3, True)
    assert by["TG"].raw_level == "Teilreisewarnung"
    # Мексика: флагов нет, но в тексте регионы «dringend abgeraten» — эвристика
    assert by["MX"].reading == R(0, 2, True)
    assert "im Text" in by["MX"].raw_level
    # Без деталей уровень есть, выдержки нет, ссылка на opendata
    assert by["FR"].reading == R(0)
    assert by["FR"].excerpt == ""
    assert "/opendata/travelwarning/" in by["FR"].url


@pytest.mark.parametrize("raw", [{}, {"response": {}}, {"response": {"contentList": []}}, []])
def test_de_empty_response_is_failure(raw: Any) -> None:
    with pytest.raises(ValueError):
        de_aa.parse(raw, details={}, fetched_at=NOW)


def test_ca_levels_regions_and_links() -> None:
    result = ca_gac.parse(load("ca/index-updated.json"), fetched_at=NOW)
    by = {a.country: a for a in result.advisories}
    assert "PT-20" not in by  # Азоры — регион, не страна
    assert by["UA"].reading == R(3)
    assert by["UA"].url == "https://travel.gc.ca/destinations/ukraine"
    assert by["MX"].reading == R(1, None, True)
    assert by["BH"].reading == R(2)
    # «Editorial change» не выдаётся за причину
    assert by["UA"].excerpt == "Avoid all travel"


def test_ca_broken_response_raises() -> None:
    with pytest.raises(ValueError):
        ca_gac.parse({"data": {}}, fetched_at=NOW)


def _de_entry(name: str, iso: str) -> dict[str, Any]:
    flags = dict.fromkeys(
        ("warning", "partialWarning", "situationWarning", "situationPartWarning"), False
    )
    return {"countryCode": iso, "countryName": name, "lastModified": 0, **flags}


def _de_detail(cid: str, security: str) -> dict[str, Any]:
    return {"response": {cid: {"content": f"<h3>Sicherheit</h3><p>{security}</p>"}}}


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        # Реальные формулировки AA 08.12.2026: «abgeraten» на всю страну — без флагов
        ("Kuba", "Von Reisen nach Kuba wird derzeit dringend abgeraten.", R(2)),
        (
            "Vereinigte Arabische Emirate",
            "Von nicht notwendigen Reisen in die Vereinigten Arabischen Emirate wird abgeraten.",
            R(2),
        ),
        (
            "Demokratische Volksrepublik Korea (Nordkorea)",
            "Von Reisen in die Demokratische Volksrepublik Korea wird dringend abgeraten.",
            R(2),
        ),
        # Часть страны — региональный уровень, вся страна остаётся 0
        ("Republik Moldau", "Von Reisen nach Transnistrien wird abgeraten.", R(0, 2, True)),
        # «abgeraten» не о поездках — не уровень
        ("Gabun", "Von der Nutzung veralteter Fähren wird abgeraten.", R(0)),
    ],
)
def test_de_text_advice_without_flags(name: str, text: str, expected: R) -> None:
    raw = {"response": {"contentList": [1], "1": _de_entry(name, "XX")}}
    result = de_aa.parse(raw, details={"1": _de_detail("1", text)}, fetched_at=NOW)
    assert result.advisories[0].reading == expected


@pytest.mark.parametrize("api_name", ["", "Vereinigte Arabische Emirate (VAE) neu"])
def test_de_whole_country_level_survives_name_glitch(api_name: str) -> None:
    text = "Von nicht notwendigen Reisen in die Vereinigten Arabischen Emirate wird abgeraten."
    raw = {"response": {"contentList": [1], "1": _de_entry(api_name, "AE")}}
    result = de_aa.parse(raw, details={"1": _de_detail("1", text)}, fetched_at=NOW)
    assert result.advisories[0].reading == R(2)
