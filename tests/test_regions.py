from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from threatmap.adapters import at_bmeia, nl_bz, tw_boca, uk_fcdo
from threatmap.core import regions
from threatmap.core.models import LevelReading, RegionNote
from threatmap.output import advisory_to_dict
from threatmap.translate import translate_regions

from .conftest import FIXTURES, NOW, load
from .test_merge_view import adv


def test_collect_filters_whole_level_duplicates_and_unknown() -> None:
    notes = regions.collect(
        [(3, "North: do not go."), (1, "Whole country."), (3, "north: do not go."), (None, "?")],
        whole=1,
    )
    assert notes == (RegionNote(3, "North: do not go."),)


def test_collect_limits_and_sorts_strictest_first() -> None:
    many = regions.NOTES_MAX + 4
    notes = regions.collect([(2, f"R{i}") for i in range(many)] + [(3, "Top")], whole=0)
    assert len(notes) == regions.NOTES_MAX
    assert notes[0].level == 2  # «Top» за пределами лимита — отбор по порядку источника


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Reconsider travel to North Kosovo area due to risk of unrest.", [2]),
        ("Do not travel within 50 kilometres of the border.", [3]),
        ("Exercise normal precautions.", []),
    ],
)
def test_english(text: str, expected: list[int]) -> None:
    assert [lvl for lvl, _ in regions.english_sentences(text)] == expected


def test_german_skips_instructions_and_strips_headings() -> None:
    found = regions.german_sentences(
        "Sicherheit - Teilreisewarnung Vor Reisen in die Präfektur Kpendjal wird gewarnt. "
        "Von Reisen in die Region Savanes wird dringend abgeraten. "
        "Führen Sie Reisen in Regionen, von denen abgeraten wird, nur mit Konzept durch."
    )
    assert found == [
        (3, "Vor Reisen in die Präfektur Kpendjal wird gewarnt."),
        (2, "Von Reisen in die Region Savanes wird dringend abgeraten."),
    ]


def test_japanese_takes_last_level_and_skips_nationwide() -> None:
    found = regions.japanese_sentences(
        "●国境から30km以内では危険レベル３を継続します。ウクライナ全土に対して危険レベル４。"
        "州の地域をレベル２からレベル１に引き下げます。"
    )
    assert [lvl for lvl, _ in found] == [3, 1]


def test_uk_list_under_heading(countries_cfg: dict[str, Any]) -> None:
    result = uk_fcdo.parse(
        load("uk/index.json"),
        countries={"ukraine": load("uk/ukraine.json")},
        slug_to_iso2=countries_cfg["uk_slug_to_iso2"],
        fetched_at=NOW,
    )
    ua = next(a for a in result.advisories if a.country == "UA")
    texts = [n.text for n in ua.regions]
    assert ua.regions[0].level == 3 and "Crimea" in texts[0]
    belarus = next(t for t in texts if "Belarus" in t)
    # Пункты списка собраны, пояснение «This is due to…» — нет
    assert "Volyn, Rivne, Zhytomyr" in belarus and "This is due" not in belarus


def test_nl_regions_without_heading(countries_cfg: dict[str, Any]) -> None:
    result = nl_bz.parse(
        load("nl/traveladvice_page0.json"),
        fetched_at=NOW,
        iso3_to_iso2=countries_cfg["iso3_to_iso2"],
    )
    ge = next(a for a in result.advisories if a.country == "GE")
    assert ge.regions[0].level == 3 and ge.regions[0].text.startswith("De kleurcode")


def test_at_one_note_per_level() -> None:
    page = (FIXTURES / "at" / "aegypten.html").read_text("utf-8")
    eg = at_bmeia.parse({"aegypten": "EG"}, pages={"aegypten": page}, fetched_at=NOW)
    levels = [n.level for n in eg.advisories[0].regions]
    assert levels == [3, 2]


def test_tw_region_rows(countries_cfg: dict[str, Any]) -> None:
    result = tw_boca.parse(
        (FIXTURES / "tw" / "list.html").read_text("utf-8"),
        name_to_iso2=countries_cfg["en_name_to_iso2"],
        fetched_at=NOW,
    )
    th = next(a for a in result.advisories if a.country == "TH")
    assert th.regions and th.regions[0].level == 2 and "Ubon Ratchathani" in th.regions[0].text


def test_output_and_translation() -> None:
    a = adv("uk", "UA", LevelReading(0, partial_level=3, has_partial=True))
    a = type(a)(
        **{**{f: getattr(a, f) for f in a.__slots__}, "regions": (RegionNote(3, "Crimea"),)}
    )

    def fake(texts: Sequence[str], src: str, dst: str) -> list[str]:
        return [f"[{dst}]{t}" for t in texts]

    tr = translate_regions([a], fake, {}, budget=50)
    assert set(tr["Crimea"]) == {"es", "ru", "uk"}
    d = advisory_to_dict(a, region_tr=tr)
    assert d["regions"] == [{"level": 3, "text": "Crimea", "tr": tr["Crimea"]}]
    assert advisory_to_dict(a)["regions"][0]["tr"] == {}
