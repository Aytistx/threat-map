"""Теги причин по ключевым словам. ЭВРИСТИКА: так и подписывается в интерфейсе.

Теги — коды, их перевод на en/ru/uk живёт во фронте (site/i18n.js).
Порядок словаря = порядок показа (самое тяжёлое первым).
"""

from __future__ import annotations

import re

_TAG_PATTERNS: dict[str, tuple[str, ...]] = {
    "armed_conflict": (
        r"armed conflict",
        r"\bwar\b",
        r"military (?:activity|action|conflict|operations?)",
        r"hostilities",
        r"\binvasion\b",
        r"missile",
        r"airstrikes?",
        r"\bkrieg",
        r"bewaffnete",
    ),
    "terrorism": (r"terroris",),
    "civil_unrest": (
        r"civil unrest",
        r"\bunrest\b",
        r"\bcoup\b",
        r"political (?:violence|tension)",
        r"demonstrations",
    ),
    "kidnapping": (r"kidnap", r"hostage"),
    "wrongful_detention": (r"wrongful detention", r"arbitrary (?:enforcement|detention)"),
    "crime": (r"\bcrime\b", r"criminal", r"\bpiracy\b"),
    "health": (r"\bhealth\b", r"outbreak", r"epidemic"),
    "natural_disaster": (
        r"natural disasters?",
        r"earthquake",
        r"hurricane",
        r"volcan",
        r"cyclone",
        r"flooding",
    ),
    "landmines": (r"landmines?", r"unexploded ordnance"),
}

_COMPILED: dict[str, re.Pattern[str]] = {
    tag: re.compile("|".join(patterns), re.IGNORECASE) for tag, patterns in _TAG_PATTERNS.items()
}

REASON_TAGS: tuple[str, ...] = tuple(_TAG_PATTERNS)

_US_DUE_TO_RE = re.compile(r"\bdue to\b(?P<reasons>.+?)(?:\.|$)", re.IGNORECASE)


def reason_tags(text: str) -> tuple[str, ...]:
    """Коды причин, найденные в тексте, в фиксированном порядке без повторов."""
    return tuple(tag for tag, pattern in _COMPILED.items() if pattern.search(text))


def us_reason_clause(summary_text: str) -> str:
    """Перечень причин из первой фразы Госдепа: «… due to terrorism, crime, and kidnapping.»

    Пустая строка, если формулировки «due to» нет (например, Level 1).
    """
    match = _US_DUE_TO_RE.search(summary_text)
    return match.group("reasons").strip() if match else ""
