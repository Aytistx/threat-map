"""Кому из подписчиков какие изменения отправлять (чисто, без I/O).

На вход — изменения этого запуска в публичном виде (как в changes.json) и получатели,
которых отдал воркер подписок; на выход — {chat_id: {страна: [изменения]}}.
Тексты сообщений собирает threatmap/messages.py, отправляет threatmap/notify.py.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

# Срочное — бесплатно всегда: прятать призыв уехать за оплату нельзя (решение 05.12)
URGENT_KINDS = frozenset({"leave_now", "staff_departure", "embassy_suspended", "consensus_up"})
_KIND_CATEGORY = {
    "level_up": "level_up",
    "level_down": "level_down",
    "wording_changed": "wording",
    "airspace": "airspace",
}
# Тот же список — PAID_CATS в worker/src/logic.js (экран настроек показывает по нему замки)
PAID_CATS = ("level_up", "level_down", "wording", "airspace")
ALL_CATS = frozenset({"urgent", *PAID_CATS})
DEFAULT_CATS = frozenset({"urgent", "level_up"})
SOURCES = frozenset({"us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp"})

Change = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Settings:
    cats: frozenset[str] = DEFAULT_CATS
    sources: frozenset[str] = frozenset()  # пусто — все МИДы
    quiet_on: bool = False
    quiet_from: int = 23
    quiet_to: int = 8
    quiet_urgent: bool = True  # срочное приходит и в тихие часы
    tz_minutes: int = 0


@dataclass(frozen=True, slots=True)
class Recipient:
    chat_id: int
    lang: str
    plan: str
    settings: Settings
    countries: Mapping[str, str]  # ISO → название на языке пользователя


def _hour(value: Any, default: int) -> int:
    ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 23
    return value if ok else default


def parse_settings(raw: Any) -> Settings:
    """Настройки от воркера. Он уже нормализует их, но ответ сети — не повод падать."""
    if not isinstance(raw, Mapping):
        return Settings()
    cats_raw = raw.get("cats")
    cats = set(DEFAULT_CATS)
    if isinstance(cats_raw, Mapping):
        for cat in ALL_CATS:
            value = cats_raw.get(cat)
            if value is True:
                cats.add(cat)
            elif value is False:
                cats.discard(cat)
    sources_raw = raw.get("sources")
    sources = (
        frozenset(s for s in sources_raw if s in SOURCES)
        if isinstance(sources_raw, list)
        else frozenset()
    )
    quiet_raw = raw.get("quiet")
    quiet: Mapping[str, Any] = quiet_raw if isinstance(quiet_raw, Mapping) else {}
    tz_raw = raw.get("tz")
    tz = tz_raw if isinstance(tz_raw, int) and not isinstance(tz_raw, bool) else 0
    tz_ok = -720 <= tz <= 840
    return Settings(
        cats=frozenset(cats),
        sources=sources,
        quiet_on=quiet.get("on") is True,
        quiet_from=_hour(quiet.get("from"), 23),
        quiet_to=_hour(quiet.get("to"), 8),
        quiet_urgent=quiet.get("urgent") is not False,
        tz_minutes=tz if tz_ok else 0,
    )


def parse_recipient(raw: Any) -> Recipient | None:
    if not isinstance(raw, Mapping):
        return None
    chat_id = raw.get("chat_id")
    countries = raw.get("countries")
    if not isinstance(chat_id, int) or isinstance(chat_id, bool) or chat_id <= 0:
        return None
    if not isinstance(countries, Mapping):
        return None
    lang = raw.get("lang")
    return Recipient(
        chat_id=chat_id,
        lang=lang if lang in ("en", "es", "ru", "uk") else "en",
        plan="plus" if raw.get("plan") == "plus" else "free",
        settings=parse_settings(raw.get("settings")),
        countries={str(k): str(v) for k, v in countries.items()},
    )


def category(kind: str) -> str | None:
    return "urgent" if kind in URGENT_KINDS else _KIND_CATEGORY.get(kind)


def enabled_categories(r: Recipient) -> frozenset[str]:
    allowed = ALL_CATS if r.plan == "plus" else frozenset({"urgent"})
    return r.settings.cats & allowed


def is_quiet(s: Settings, now: datetime) -> bool:
    if not s.quiet_on or s.quiet_from == s.quiet_to:
        return False
    hour = (now.astimezone(UTC) + timedelta(minutes=s.tz_minutes)).hour
    if s.quiet_from < s.quiet_to:
        return s.quiet_from <= hour < s.quiet_to
    return hour >= s.quiet_from or hour < s.quiet_to  # через полночь: 23 → 8


def wanted(change: Change, r: Recipient, now: datetime) -> bool:
    if str(change.get("country")) not in r.countries:
        return False
    cat = category(str(change.get("kind")))
    if cat is None or cat not in enabled_categories(r):
        return False
    src = change.get("src")
    # У сводного уровня источника нет — фильтр по МИДам его не отсекает
    if src is not None and r.settings.sources and src not in r.settings.sources:
        return False
    # Тихие часы: изменение не откладывается, а пропускается (отложенной очереди пока нет)
    return not (is_quiet(r.settings, now) and (cat != "urgent" or not r.settings.quiet_urgent))


def select(
    changes: Sequence[Change], recipients: Sequence[Recipient], now: datetime
) -> dict[int, dict[str, list[Change]]]:
    """{chat_id: {страна: изменения}}; порядок изменений и стран — как во входе."""
    out: dict[int, dict[str, list[Change]]] = {}
    for r in recipients:
        per_country: dict[str, list[Change]] = {}
        for change in changes:
            if wanted(change, r, now):
                per_country.setdefault(str(change["country"]), []).append(change)
        if per_country:
            out[r.chat_id] = per_country
    return out
