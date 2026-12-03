from __future__ import annotations

from datetime import UTC, datetime

import pytest

from threatmap.core.models import Advisory, LevelReading

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _advisory(**overrides: object) -> Advisory:
    fields: dict[str, object] = {
        "source": "us",
        "country": "UA",
        "raw_level": "Level 4: Do Not Travel",
        "reading": LevelReading(3),
        "text": "",
        "text_hash": "0" * 64,
        "url": "https://example.org",
        "published_at": None,
        "fetched_at": NOW,
    }
    fields.update(overrides)
    return Advisory(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize("level", [-1, 4, True])
def test_reading_rejects_out_of_scale(level: int) -> None:
    with pytest.raises(ValueError):
        LevelReading(level)


def test_reading_partial_requires_flag() -> None:
    with pytest.raises(ValueError):
        LevelReading(1, partial_level=3)


def test_reading_partial_must_exceed_whole() -> None:
    with pytest.raises(ValueError):
        LevelReading(2, partial_level=2, has_partial=True)


def test_reading_unknown_level_with_partial_is_allowed() -> None:
    assert LevelReading(None, partial_level=3, has_partial=True).partial_level == 3


def test_advisory_ok() -> None:
    assert _advisory().country == "UA"


@pytest.mark.parametrize("country", ["ua", "UKR", "", "BO1"])
def test_advisory_rejects_non_iso_country(country: str) -> None:
    with pytest.raises(ValueError):
        _advisory(country=country)


def test_advisory_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError):
        _advisory(fetched_at=datetime(2026, 12, 3, 12, 0))
