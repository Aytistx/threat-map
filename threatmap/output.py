"""Форматирование представлений в JSON-структуры для карты (без записи на диск)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from threatmap.core.models import Advisory
from threatmap.core.reasons import REASON_TAGS
from threatmap.core.view import CountryView

METHODOLOGY_VERSION = "v1-heuristic"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def advisory_to_dict(adv: Advisory) -> dict[str, Any]:
    # Полный текст не публикуем: только уровень, выдержку и ссылку на первоисточник
    return {
        "src": adv.source,
        "level": adv.reading.level,
        "partial_level": adv.reading.partial_level,
        "has_partial": adv.reading.has_partial,
        "raw": adv.raw_level,
        "excerpt": adv.excerpt,
        "tags": list(adv.reason_tags),
        "url": adv.url,
        "updated": _iso(adv.published_at),
    }


def view_to_dict(view: CountryView) -> dict[str, Any]:
    tags = {t for a in view.advisories for t in a.reason_tags}
    return {
        "consensus": view.score.consensus_level,
        "max": view.score.max_level,
        "alarmed": view.score.alarmed,
        "known": view.score.known,
        "partial": view.has_partial,
        "tags": [t for t in REASON_TAGS if t in tags],
        "sources": [advisory_to_dict(a) for a in view.advisories],
    }


def countries_doc(views: Mapping[str, CountryView], *, built_at: datetime) -> dict[str, Any]:
    return {
        "built_at": built_at.isoformat(),
        "methodology": METHODOLOGY_VERSION,
        "countries": {code: view_to_dict(v) for code, v in views.items()},
    }
