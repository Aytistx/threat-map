"""Форматирование представлений в JSON-структуры для карты (без записи на диск)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from threatmap.core.models import Advisory, Signal
from threatmap.core.reasons import REASON_TAGS
from threatmap.core.view import CountryView

METHODOLOGY_VERSION = "v1-heuristic"
FEED_LIMIT = 100
COUNTRY_CHANGES_DAYS = 30
COUNTRY_CHANGES_LIMIT = 10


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


def signal_to_public(sig: Signal) -> dict[str, Any]:
    return {
        "kind": str(sig.kind),
        "country": sig.country,
        "src": sig.source,
        "strength": str(sig.strength),
        "before": sig.before,
        "after": sig.after,
        "evidence": sig.evidence,
        "url": sig.url,
        "at": sig.detected_at.isoformat(),
    }


def feed_doc(signals: list[Signal], *, built_at: datetime) -> dict[str, Any]:
    """Лента: последние изменения, новые сверху."""
    ordered = sorted(signals, key=lambda s: s.detected_at, reverse=True)[:FEED_LIMIT]
    return {"built_at": built_at.isoformat(), "changes": [signal_to_public(s) for s in ordered]}


def recent_by_country(signals: list[Signal], *, now: datetime) -> dict[str, list[dict[str, Any]]]:
    since = now - timedelta(days=COUNTRY_CHANGES_DAYS)
    out: dict[str, list[dict[str, Any]]] = {}
    for sig in sorted(signals, key=lambda s: s.detected_at, reverse=True):
        if sig.detected_at < since:
            break
        items = out.setdefault(sig.country, [])
        if len(items) < COUNTRY_CHANGES_LIMIT:
            items.append(signal_to_public(sig))
    return out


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
    recent: Mapping[str, list[dict[str, Any]]] | None = None,
    airspace: Iterable[Advisory] = (),
) -> dict[str, Any]:
    countries = {code: view_to_dict(v, translations) for code, v in views.items()}
    # EASA — отдельный слой: в балл не входит, показывается блоком «воздушное пространство»
    for adv in airspace:
        if adv.country in countries:
            countries[adv.country]["airspace"] = {
                "title": adv.raw_level,
                "url": adv.url,
                "issued": _iso(adv.published_at),
            }
    for code, items in (recent or {}).items():
        if code in countries:
            countries[code]["changes"] = items
    return {
        "built_at": built_at.isoformat(),
        "methodology": METHODOLOGY_VERSION,
        "countries": countries,
    }
