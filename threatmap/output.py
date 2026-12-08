"""Форматирование представлений в JSON-структуры для карты (без записи на диск)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

from threatmap.core.card import source_card_state
from threatmap.core.models import Advisory, Signal, Strength
from threatmap.core.reasons import REASON_TAGS
from threatmap.core.view import SCORED_SOURCES, CountryView

METHODOLOGY_VERSION = "v1-heuristic"
FEED_LIMIT = 100
COUNTRY_CHANGES_DAYS = 30
COUNTRY_CHANGES_LIMIT = 10


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


Translations = Mapping[tuple[str, str], Mapping[str, str]]
# Перевод цитат ленты: текст цитаты → {язык: перевод}
EvidenceTranslations = Mapping[str, Mapping[str, str]]
# Для смены уровня цитата в интерфейсе не показывается — и переводить её незачем
EVIDENCE_HIDDEN_KINDS = frozenset({"level_up", "level_down"})


# Перевод фраз о районах: текст → {язык: перевод}
RegionTranslations = Mapping[str, Mapping[str, str]]


def advisory_to_dict(
    adv: Advisory,
    translations: Translations | None = None,
    region_tr: RegionTranslations | None = None,
) -> dict[str, Any]:
    # Полный текст не публикуем: только уровень, выдержку, короткие фразы о районах и ссылку
    tr = (translations or {}).get((adv.source, adv.country))
    rtr = region_tr or {}
    return {
        "src": adv.source,
        "state": str(source_card_state(adv.reading, source_ok=True)),
        "level": adv.reading.level,
        "partial_level": adv.reading.partial_level,
        "has_partial": adv.reading.has_partial,
        "raw": adv.raw_level,
        "excerpt": adv.excerpt,
        # Машинный перевод выдержки по языкам интерфейса; оригинал — в excerpt
        "excerpt_tr": dict(tr) if tr else {},
        "tags": list(adv.reason_tags),
        "regions": [
            {"level": n.level, "text": n.text, "tr": dict(rtr.get(n.text, {}))} for n in adv.regions
        ],
        "url": adv.url,
        "updated": _iso(adv.published_at),
    }


def signal_to_public(
    sig: Signal, evidence_tr: EvidenceTranslations | None = None
) -> dict[str, Any]:
    tr = (evidence_tr or {}).get(sig.evidence) if sig.evidence else None
    return {
        "kind": str(sig.kind),
        "country": sig.country,
        "src": sig.source,
        "strength": str(sig.strength),
        "before": sig.before,
        "after": sig.after,
        "evidence": sig.evidence,
        "evidence_tr": dict(tr) if tr else {},
        "url": sig.url,
        "at": sig.detected_at.isoformat(),
        # Прежний текст — в оригинале: дифф перевода показывал бы разницу переводчика
        **({"previous": sig.previous} if sig.previous else {}),
    }


def _feed_signals(signals: Iterable[Signal]) -> list[Signal]:
    return sorted(signals, key=lambda s: s.detected_at, reverse=True)[:FEED_LIMIT]


def _recent_signals(signals: Iterable[Signal], now: datetime) -> dict[str, list[Signal]]:
    since = now - timedelta(days=COUNTRY_CHANGES_DAYS)
    out: dict[str, list[Signal]] = {}
    for sig in sorted(signals, key=lambda s: s.detected_at, reverse=True):
        if sig.detected_at < since:
            break
        items = out.setdefault(sig.country, [])
        if len(items) < COUNTRY_CHANGES_LIMIT:
            items.append(sig)
    return out


def published_signals(signals: list[Signal], *, now: datetime) -> list[Signal]:
    """Сигналы, которые попадут в ленту или карточки, — только их цитаты стоит переводить."""
    seen = {id(s): s for s in _feed_signals(signals)}
    for items in _recent_signals(signals, now).values():
        seen.update({id(s): s for s in items})
    return [s for s in seen.values() if s.evidence and str(s.kind) not in EVIDENCE_HIDDEN_KINDS]


def feed_doc(
    signals: list[Signal],
    *,
    built_at: datetime,
    evidence_tr: EvidenceTranslations | None = None,
) -> dict[str, Any]:
    """Лента: последние изменения, новые сверху."""
    return {
        "built_at": built_at.isoformat(),
        "changes": [signal_to_public(s, evidence_tr) for s in _feed_signals(signals)],
    }


def fresh_week(signals: Iterable[Signal], *, now: datetime) -> int:
    """Сколько заметных изменений за 7 дней в ленте — число на кнопке «Что изменилось».

    Считаем при сборке, а не в браузере: тогда карте не нужно ждать changes.json (126 КБ),
    ленту она грузит только по нажатию. Сборка идёт каждый час — счётчик отстаёт не больше.
    """
    since = now - timedelta(days=7)
    return sum(
        1
        for s in _feed_signals(signals)
        if s.detected_at > since and s.strength is not Strength.LOW
    )


def recent_by_country(
    signals: list[Signal],
    *,
    now: datetime,
    evidence_tr: EvidenceTranslations | None = None,
) -> dict[str, list[dict[str, Any]]]:
    return {
        code: [signal_to_public(s, evidence_tr) for s in items]
        for code, items in _recent_signals(signals, now).items()
    }


def missing_sources(
    view: CountryView, source_ok: Mapping[str, bool] | None = None
) -> list[dict[str, str]]:
    """Источники балла, которых нет в карточке, и почему: не покрывают страну или недоступны."""
    present = {a.source for a in view.advisories}
    ok = source_ok or {}
    return [
        {"src": src, "state": str(source_card_state(None, source_ok=ok.get(src, True)))}
        for src in SCORED_SOURCES
        if src not in present
    ]


def view_to_dict(
    view: CountryView,
    translations: Translations | None = None,
    source_ok: Mapping[str, bool] | None = None,
    region_tr: RegionTranslations | None = None,
) -> dict[str, Any]:
    tags = {t for a in view.advisories for t in a.reason_tags}
    return {
        "consensus": view.score.consensus_level,
        "max": view.score.max_level,
        "alarmed": view.score.alarmed,
        "known": view.score.known,
        "partial": view.has_partial,
        "spread": view.spread,
        "tags": [t for t in REASON_TAGS if t in tags],
        "sources": [advisory_to_dict(a, translations, region_tr) for a in view.advisories],
        "missing": missing_sources(view, source_ok),
    }


def countries_doc(
    views: Mapping[str, CountryView],
    *,
    built_at: datetime,
    translations: Translations | None = None,
    recent: Mapping[str, list[dict[str, Any]]] | None = None,
    airspace: Iterable[Advisory] = (),
    source_ok: Mapping[str, bool] | None = None,
    region_tr: RegionTranslations | None = None,
) -> dict[str, Any]:
    countries = {
        code: view_to_dict(v, translations, source_ok, region_tr) for code, v in views.items()
    }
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


# Поля, нужные для раскраски карты; всё остальное — в файле страны по клику
SUMMARY_FIELDS = ("consensus", "max", "partial", "spread")


def split_countries_doc(doc: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Полный документ → (лёгкая сводка для карты, {ISO: детали карточки}).

    Карта в Telegram открывается на телефоне: детали 10 МИДов с районами и
    переводами на 4 языка грузим только для страны, которую открыли.
    """
    countries: Mapping[str, Mapping[str, Any]] = doc["countries"]
    summary = {
        "built_at": doc["built_at"],
        "methodology": doc["methodology"],
        "countries": {code: {k: c.get(k) for k in SUMMARY_FIELDS} for code, c in countries.items()},
    }
    details = {code: {"built_at": doc["built_at"], **c} for code, c in countries.items()}
    return summary, details
