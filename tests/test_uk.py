from __future__ import annotations

from typing import Any

import pytest

from threatmap.adapters import uk_fcdo
from threatmap.core.models import LevelReading as R
from threatmap.core.models import ParseResult

from .conftest import NOW, load

SLUGS = ("ukraine", "mexico", "france", "israel", "togo", "russia")


def _parse(cfg: dict[str, Any]) -> ParseResult:
    pages = {slug: load(f"uk/{slug}.json") for slug in SLUGS}
    return uk_fcdo.parse(
        load("uk/index.json"),
        countries=pages,
        slug_to_iso2=cfg["uk_slug_to_iso2"],
        fetched_at=NOW,
    )


def test_uk_levels_excerpts_links(countries_cfg: dict[str, Any]) -> None:
    result = _parse(countries_cfg)
    by = {a.country: a for a in result.advisories}
    assert by["RU"].reading == R(3)
    assert by["RU"].excerpt.startswith("FCDO advises against all travel to Russia")
    assert "armed_conflict" in by["RU"].reason_tags
    # Только регионы: страна целиком без оговорок, регионы — «не ехать»
    assert by["UA"].reading == R(0, 3, True)
    assert by["MX"].reading == R(0, 2, True)
    assert by["FR"].reading == R(0)
    assert by["FR"].excerpt.startswith("There is an increased likelihood of demonstrations")
    assert by["FR"].reason_tags == ("civil_unrest",)
    assert "travel insurance" not in by["UA"].excerpt
    assert by["UA"].url == "https://www.gov.uk/foreign-travel-advice/ukraine"
    assert by["UA"].published_at is not None


def test_uk_unmapped_slug_is_error(countries_cfg: dict[str, Any]) -> None:
    errors = _parse(countries_cfg).errors
    assert any("atlantis" in e for e in errors)


def test_uk_missing_page_is_error_not_level(countries_cfg: dict[str, Any]) -> None:
    result = uk_fcdo.parse(
        load("uk/index.json"),
        countries={},
        slug_to_iso2=countries_cfg["uk_slug_to_iso2"],
        fetched_at=NOW,
    )
    assert result.advisories == ()
    assert any("ukraine" in e for e in result.errors)


@pytest.mark.parametrize("raw", [{}, {"links": {}}, {"links": {"children": []}}, None])
def test_uk_broken_index_raises(raw: Any) -> None:
    with pytest.raises(ValueError):
        uk_fcdo.parse_index(raw)


def test_uk_unknown_alert_status_gives_none() -> None:
    raw = {"details": {"alert_status": ["brand_new_status"], "parts": []}}
    [adv] = uk_fcdo.parse_country(raw, slug="x", iso=["FR"], fetched_at=NOW)
    assert adv.reading.level is None


def test_warnings_excerpt_dedupes_heading_and_punctuates() -> None:
    blocks = [
        "Your travel insurance could be invalidated if you travel against advice.",
        "FCDO advises against all travel to Russia",
        "FCDO advises against all travel to Russia due to the invasion of Ukraine.",
        "FCDO advises against all travel to Crimea",
    ]
    assert uk_fcdo.warnings_excerpt(blocks) == (
        "FCDO advises against all travel to Russia due to the invasion of Ukraine. "
        "FCDO advises against all travel to Crimea."
    )


def test_warnings_excerpt_falls_back_to_first_real_paragraph() -> None:
    blocks = [
        "Demonstrations",
        "There is an increased likelihood of demonstrations across the country.",
    ]
    assert uk_fcdo.warnings_excerpt(blocks).startswith("There is an increased")
    assert uk_fcdo.warnings_excerpt([]) == ""


def test_warnings_excerpt_skips_generic_safety_line() -> None:
    blocks = [
        "No travel can be guaranteed safe. Read all the advice in this guide.",
        "Demonstrations",
    ]
    assert uk_fcdo.warnings_excerpt(blocks) == ""
