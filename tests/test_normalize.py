from __future__ import annotations

import pytest

from threatmap.core.models import LevelReading
from threatmap.core.normalize import normalize_ca, normalize_de, normalize_uk, normalize_us

R = LevelReading


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Antigua and Barbuda - Level 1: Exercise Normal Precautions", R(0)),
        ("Mexico - Level 2: Exercise Increased Caution", R(1)),
        ("Nigeria - Level 3: Reconsider Travel", R(2)),
        ("Ukraine - Level 4: Do Not Travel", R(3)),
        ("ukraine - level 4: do not travel", R(3)),
        ("Somewhere - Level 5: Unknown", R(None)),
        ("Somewhere - Level 0", R(None)),
        ("Somewhere - Level 12: typo", R(None)),
        ("", R(None)),
    ],
)
def test_normalize_us(title: str, expected: LevelReading) -> None:
    assert normalize_us(title) == expected


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ([], R(0)),
        (["avoid_all_but_essential_travel_to_whole_country"], R(2)),
        (["avoid_all_travel_to_whole_country"], R(3)),
        (["avoid_all_travel_to_parts"], R(0, 3, True)),
        (
            ["avoid_all_travel_to_parts", "avoid_all_but_essential_travel_to_parts"],
            R(0, 3, True),
        ),
        (
            ["avoid_all_but_essential_travel_to_whole_country", "avoid_all_travel_to_parts"],
            R(2, 3, True),
        ),
        # Регион не выше страны целиком — региональная пометка не нужна
        (
            ["avoid_all_travel_to_whole_country", "avoid_all_but_essential_travel_to_parts"],
            R(3),
        ),
        (["something_new_from_fcdo"], R(None)),
        (["avoid_all_travel_to_parts", "something_new_from_fcdo"], R(None)),
    ],
)
def test_normalize_uk(statuses: list[str], expected: LevelReading) -> None:
    assert normalize_uk(statuses) == expected


def test_normalize_uk_rejects_plain_string() -> None:
    with pytest.raises(TypeError):
        normalize_uk("avoid_all_travel_to_parts")


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ((False, False, False, False), R(0)),
        ((True, False, False, False), R(3)),
        ((False, False, True, False), R(2)),
        ((False, True, False, False), R(0, 3, True)),
        ((False, False, False, True), R(0, 2, True)),
        ((False, True, True, False), R(2, 3, True)),
        ((True, True, False, False), R(3)),
        ((False, False, True, True), R(2)),
    ],
)
def test_normalize_de(flags: tuple[bool, bool, bool, bool], expected: LevelReading) -> None:
    warning, partial, situation, situation_part = flags
    result = normalize_de(
        warning=warning,
        partial_warning=partial,
        situation_warning=situation,
        situation_part_warning=situation_part,
    )
    assert result == expected


@pytest.mark.parametrize(
    ("state", "regional", "expected"),
    [
        (0, False, R(0)),
        (1, False, R(1)),
        (2, True, R(2, None, True)),
        (3, True, R(3)),
        (4, False, R(None)),
        (-1, False, R(None)),
        ("2", False, R(None)),
        (True, False, R(None)),
        (None, False, R(None)),
    ],
)
def test_normalize_ca(state: object, regional: bool, expected: LevelReading) -> None:
    assert normalize_ca(state, has_regional_advisory=regional) == expected
