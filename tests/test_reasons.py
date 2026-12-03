from __future__ import annotations

import pytest

from threatmap.core.reasons import reason_tags, us_reason_clause


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("terrorism, crime, and kidnapping", ("terrorism", "kidnapping", "crime")),
        ("the Russia-Ukraine war", ("armed_conflict",)),
        ("unrest and terrorism", ("terrorism", "civil_unrest")),
        ("wrongful detention and other risks", ("wrongful_detention",)),
        # «war» внутри слова не должен давать конфликт
        ("software warnings and awards", ()),
        ("", ()),
    ],
)
def test_reason_tags(text: str, expected: tuple[str, ...]) -> None:
    assert reason_tags(text) == expected


def test_us_reason_clause() -> None:
    lead = "Exercise increased caution in Mexico due to terrorism, crime, and kidnapping."
    assert us_reason_clause(lead) == "terrorism, crime, and kidnapping"
    assert us_reason_clause("Exercise normal precaution in Tonga.") == ""
