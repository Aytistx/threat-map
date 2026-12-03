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


Translations = Mapping[tuple[str, str], Mapping[str, str]]


def advisory_to_dict(adv: Advisory, translations: Translations | None = None) -> dict[str, Any]:
    # Полный текст не публикуем: только уровень, выдержку и ссылку на первоисточник
    tr = (translations or {}).get((adv.source, adv.country))
    return {
        "src": adv.source,
        "level": adv.reading.level,
        "partial_level": adv.reading.partial_level,
        "has_partial": adv.reading.has_partial,
        "raw": adv.raw_level,
        "excerpt": adv.excerpt,
        # Машинный перевод выдержки по языкам интерфейса; оригинал — в excerpt
        "excerpt_tr": dict(tr) if tr else {},
        "tags": list(adv.reason_tags),
        "url": adv.url,
        "updated": _iso(adv.published_at),
    }


def view_to_dict(view: CountryView, translations: Translations | None = None) -> dict[str, Any]:
    tags = {t for a in view.advisories for t in a.reason_tags}
    return {
        "consensus": view.score.consensus_level,
        "max": view.score.max_level,
        "alarmed": view.score.alarmed,
        "known": view.score.known,
        "partial": view.has_partial,
        "tags": [t for t in REASON_TAGS if t in tags],
        "sources": [advisory_to_dict(a, translations) for a in view.advisories],
    }


def countries_doc(
    views: Mapping[str, CountryView],
    *,
    built_at: datetime,
    translations: Translations | None = None,
) -> dict[str, Any]:
    return {
        "built_at": built_at.isoformat(),
        "methodology": METHODOLOGY_VERSION,
        "countries": {code: view_to_dict(v, translations) for code, v in views.items()},
    }
