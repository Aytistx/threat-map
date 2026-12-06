"""Кому из подписчиков какие изменения отправлять (чисто, без I/O).

На вход — изменения этого запуска в публичном виде (как в changes.json) и получатели,
которых отдал воркер подписок; на выход — {chat_id: {страна: [изменения]}}.
Тексты сообщений собирает threatmap/messages.py, отправляет threatmap/notify.py.
"""

from __future__ import annotations

import re
import unicodedata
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
    "disaster": "disaster",
}
# Тот же список — PAID_CATS в worker/src/logic.js (экран настроек показывает по нему замки)
PAID_CATS = ("level_up", "level_down", "wording", "airspace", "disaster")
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
    weekly: bool = False


@dataclass(frozen=True, slots=True)
class Recipient:
    chat_id: int
    lang: str
    plan: str
    settings: Settings
    countries: Mapping[str, str]  # ISO → название на языке пользователя
    # Страны идущей поездки (Plus): по ним приходит всё, кроме мелких правок текста
    trip_countries: frozenset[str] = frozenset()
    groups: tuple[int, ...] = ()  # группы, куда дублируются уведомления (Plus)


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
        weekly=raw.get("weekly") is True,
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
    plan = "plus" if raw.get("plan") == "plus" else "free"
    trip = raw.get("trip_countries")
    return Recipient(
        chat_id=chat_id,
        lang=parse_lang(raw.get("lang")),
        plan=plan,
        settings=parse_settings(raw.get("settings")),
        countries={str(k): str(v) for k, v in countries.items()},
        # Поездки и группы — функции Plus: без плана их не учитываем, даже если пришли
        trip_countries=frozenset(map(str, trip))
        if plan == "plus" and isinstance(trip, list)
        else frozenset(),
        groups=parse_groups(raw.get("groups")) if plan == "plus" else (),
    )


def parse_lang(value: Any) -> str:
    return value if value in ("en", "es", "ru", "uk") else "en"


def parse_groups(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    # id групп в Telegram отрицательные
    return tuple(g for g in value if isinstance(g, int) and not isinstance(g, bool) and g < 0)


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


# Во время поездки шлём всё важное независимо от настроек; смену формулировки — нет:
# это частые мелкие правки, а в дороге важен сигнал, а не шум
TRIP_CATS = frozenset({"urgent", "level_up", "level_down", "airspace", "disaster"})


def wanted(change: Change, r: Recipient, now: datetime) -> bool:
    country = str(change.get("country"))
    if country not in r.countries:
        return False
    cat = category(str(change.get("kind")))
    if cat is None:
        return False
    on_trip = country in r.trip_countries
    if on_trip and cat in TRIP_CATS:
        pass
    elif cat not in enabled_categories(r):
        return False
    src = change.get("src")
    # У сводного уровня источника нет — фильтр по МИДам его не отсекает
    if not on_trip and src is not None and r.settings.sources and src not in r.settings.sources:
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


# ---------- районы и города (Plus) ----------

# Уровень района «не упоминается»: в базе NULL — значит «ещё не смотрели», поэтому отдельное число
NOT_MENTIONED = -1


@dataclass(frozen=True, slots=True)
class PlaceHit:
    src: str
    level: int | None
    text: str  # фраза на языке пользователя, если есть перевод, иначе оригинал


def _fold(text: str) -> str:
    # Без диакритики и регистра: «Antalya» = «ANTALYA», «Şanlıurfa» ≈ «Sanliurfa»
    decomposed = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _mentions(text: str, place: str) -> bool:
    folded, target = _fold(text), _fold(place).strip()
    if not target:
        return False
    # Граница слова, чтобы «Van» (Турция) не находился внутри «Vancouver»
    return re.search(r"(?<!\w)" + re.escape(target) + r"(?!\w)", folded) is not None


def place_hits(detail: Mapping[str, Any], place: str, lang: str) -> list[PlaceHit]:
    """Фразы МИДов о районах страны, где упомянуто место (эвристика по тексту, не по границам)."""
    hits: list[PlaceHit] = []
    sources = detail.get("sources")
    for source in sources if isinstance(sources, list) else []:
        if not isinstance(source, Mapping):
            continue
        regions = source.get("regions")
        for region in regions if isinstance(regions, list) else []:
            if not isinstance(region, Mapping):
                continue
            original = str(region.get("text") or "")
            tr_raw = region.get("tr")
            tr: Mapping[str, Any] = tr_raw if isinstance(tr_raw, Mapping) else {}
            texts = [original, *(str(v) for v in tr.values())]
            if any(_mentions(t, place) for t in texts):
                level = region.get("level")
                hits.append(
                    PlaceHit(
                        src=str(source.get("src") or ""),
                        level=level
                        if isinstance(level, int) and not isinstance(level, bool)
                        else None,
                        text=str(tr.get(lang) or original),
                    )
                )
    hits.sort(key=lambda h: -1 if h.level is None else h.level, reverse=True)
    return hits


def place_level(hits: Sequence[PlaceHit]) -> int:
    levels = [h.level for h in hits if h.level is not None]
    return max(levels) if levels else NOT_MENTIONED


# ---------- стихийные бедствия GDACS (Plus) ----------

DISASTER_ALERTS = ("Orange", "Red")  # зелёные — мелкие события, в уведомления не идут
MAX_SEEN = 1000


def new_disasters(
    events: Sequence[Mapping[str, Any]], seen: Sequence[str], at: datetime
) -> tuple[list[dict[str, Any]], list[str]]:
    """События GDACS, которых не было в прошлых запусках, — как изменения kind=disaster.

    Пустой seen (первый запуск) — ничего не рассылаем, только запоминаем: иначе подписчики
    получили бы разом все текущие бедствия.
    """
    first_run = not seen
    known = set(seen)
    out: list[dict[str, Any]] = []
    fresh: list[str] = []
    for e in events:
        eid = str(e.get("id") or "")
        if not eid or eid in known:
            continue
        fresh.append(eid)
        known.add(eid)
        if first_run or e.get("alert") not in DISASTER_ALERTS or not e.get("current", True):
            continue
        countries_raw = e.get("countries")
        countries: list[Any] = countries_raw if isinstance(countries_raw, list) else []
        for country in countries:
            out.append(
                {
                    "kind": "disaster",
                    "country": str(country),
                    "src": None,
                    "strength": "high" if e.get("alert") == "Red" else "medium",
                    "before": None,
                    "after": None,
                    "evidence": str(e.get("title") or ""),
                    "evidence_tr": {},
                    "url": str(e.get("url") or ""),
                    "at": at.isoformat(),
                    "alert": e.get("alert"),
                    "type": e.get("type"),
                }
            )
    return out, (list(seen) + fresh)[-MAX_SEEN:]


# ---------- предохранитель ----------

# Пороги — эвристика: в обычный час событий единицы, в день крупного кризиса — десятки.
# Сотни за один сбор почти наверняка значат сломанный парсер, а не реальные изменения.
HOLD_TOTAL = 100
HOLD_URGENT = 30


def hold_reason(changes: Sequence[Change]) -> str | None:
    """Причина придержать рассылку или None. Каждому человеку и так не больше 5 стран за
    запуск, но массовое ложное «уезжайте» подорвёт доверие ко всему боту."""
    urgent = sum(1 for c in changes if c.get("kind") in URGENT_KINDS)
    if len(changes) > HOLD_TOTAL:
        return f"событий за сбор: {len(changes)} (порог {HOLD_TOTAL})"
    if urgent > HOLD_URGENT:
        return f"срочных событий за сбор: {urgent} (порог {HOLD_URGENT})"
    return None
