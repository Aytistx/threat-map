from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from threatmap.adapters import gdacs

from .conftest import FIXTURES

# Момент снятия фикстуры: в фиде события начала декабря 2026
NOW = datetime(2026, 12, 4, 16, 0, tzinfo=UTC)
RSS = (FIXTURES / "gdacs" / "rss.xml").read_text(encoding="utf-8")


def test_parse_fixture(countries_cfg: dict[str, Any]) -> None:
    events, errors = gdacs.parse(RSS, iso3_to_iso2=countries_cfg["iso3_to_iso2"], now=NOW)
    assert events and not errors
    assert all(e.type in gdacs.EVENT_TYPES and e.alert in gdacs.ALERT_LEVELS for e in events)
    assert all(e.url.startswith("https://") for e in events)
    flood = next(e for e in events if e.id == "FL1104310")
    assert (flood.country, flood.alert, flood.current) == ("ID", "Green", True)
    assert flood.lat == pytest.approx(-4.5702304)


def test_serious_events_go_first(countries_cfg: dict[str, Any]) -> None:
    events, _ = gdacs.parse(RSS, iso3_to_iso2=countries_cfg["iso3_to_iso2"], now=NOW)
    ranks = [gdacs.ALERT_LEVELS.index(e.alert) for e in events]
    assert ranks == sorted(ranks, reverse=True)


def test_old_finished_events_dropped(countries_cfg: dict[str, Any]) -> None:
    later = datetime(2027, 6, 1, tzinfo=UTC)
    events, _ = gdacs.parse(RSS, iso3_to_iso2=countries_cfg["iso3_to_iso2"], now=later)
    assert all(e.current for e in events)


@pytest.mark.parametrize("bad", ["", "<rss><channel></channel></rss>", "<rss"])
def test_broken_feed_is_failure(bad: str) -> None:
    with pytest.raises(ValueError):
        gdacs.parse(bad, iso3_to_iso2={}, now=NOW)
