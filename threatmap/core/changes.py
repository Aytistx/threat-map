"""Детект изменений между прошлым и текущим запуском (чисто, без I/O).

Состояние прошлого запуска — снимок по каждой паре (источник, страна) плюс
сводный уровень по странам. Сигналы возникают только на переходах: фраза
«ordered departure», которая висит в тексте годами, сработает один раз — когда
появилась, а не на каждом запуске.

Текстовые детекторы — ЭВРИСТИКА по ключевым фразам с отсечкой отрицаний;
поэтому каждый сигнал несёт цитату и ссылку на первоисточник.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from threatmap.core.models import Advisory, Signal, SignalKind, Strength
from threatmap.core.text import sentences, text_hash, truncate

EVIDENCE_MAX_LEN = 220
# Версия набора текстовых детекторов. Новые фразы находят то, что висит в текстах
# давно: в первый запуск после смены версии флаги только запоминаем, без сигналов
# (2 — нидерландские фразы)
DETECTORS_VERSION = 2
# Версия разбора уровней по источнику. Поднимается, когда меняется наш парсер, а не позиция
# МИДа: в первом запуске новой версии смена уровня этого источника — не событие в мире
# (иначе в ленте «Германия повысила уровень» для шести стран из-за правки регулярки).
# de 2 — уровни по тексту «von Reisen wird abgeraten» (08.12.2026)
PARSER_VERSIONS: Mapping[str, int] = {"de": 2}
# Канада кладёт в выдержку «последнее обновление» (вплоть до заметок о прививках) —
# смена текста у неё почти всегда шум; её смену уровня ловим как обычно
WORDING_SOURCES = frozenset({"us", "uk", "de"})  # остальные — только смена уровня

_TEXT_DETECTORS: dict[SignalKind, tuple[str, ...]] = {
    SignalKind.STAFF_DEPARTURE: (
        r"ordered (?:the )?departure",
        r"authorized (?:the )?departure",
        r"family members of (?:U\.S\. )?(?:government|embassy) (?:employees|staff)",
        r"Ausreise (?:der )?(?:Familienangehörigen|Angehörigen)",
        # Нидерланды: формулировки по аналогии с шаблонами их текстов, на реальной
        # эвакуации ещё не встречались — проверить при первом срабатывании
        r"(?:personeel|medewerkers) van de (?:Nederlandse )?ambassade (?:is|zijn) "
        r"(?:tijdelijk )?(?:vertrokken|geëvacueerd|teruggehaald)",
        r"ambassade (?:is )?(?:tijdelijk )?geëvacueerd",
    ),
    SignalKind.EMBASSY_SUSPENDED: (
        r"suspended (?:its )?(?:operations|consular services)",
        r"embassy (?:is |has )?(?:closed|suspended)",
        r"Botschaft (?:ist |bleibt )?geschlossen",
        # «De Nederlandse ambassade (in Sana’a) is gesloten» — так в текстах по Сирии и Йемену
        r"ambassade(?: in [^.,]{1,40})? is (?:tijdelijk )?gesloten",
    ),
    SignalKind.LEAVE_NOW: (
        r"leave (?:the country )?(?:immediately|now)",
        r"depart immediately",
        r"while commercial (?:options|flights) (?:are|remain) available",
        r"Ausreiseaufforderung",
        r"(?:fordert|aufgefordert)[^.]{0,60}(?:auszureisen|zu verlassen)",
        # «Verlaat het land als dat op een veilige manier kan» — так по Бахрейну и Украине
        r"verlaat het land",
        r"verlaat [^.]{0,40}zo snel mogelijk",
    ),
}
_COMPILED = {
    kind: re.compile("|".join(patterns), re.IGNORECASE)
    for kind, patterns in _TEXT_DETECTORS.items()
}
# Отрицание в той же фразе перед совпадением: «no longer on ordered departure»
_NEGATION_RE = re.compile(
    r"\b(?:no longer|not|lifted|ended|nicht mehr|aufgehoben|niet meer|opgeheven|weer open)\b",
    re.I,
)
_NEGATION_WINDOW = 40


@dataclass(frozen=True, slots=True)
class SnapshotEntry:
    level: int | None
    partial_level: int | None
    has_partial: bool
    excerpt_hash: str
    flags: tuple[str, ...]  # сработавшие текстовые детекторы
    # Сама выдержка — только у источников со сменой формулировки: без неё сигнал
    # «изменили текст» нечем подтвердить («было / стало»), а хэша для этого мало
    excerpt: str = ""


@dataclass(frozen=True, slots=True)
class State:
    advisories: Mapping[str, SnapshotEntry]  # ключ "us:UA"
    consensus: Mapping[str, int | None]
    detectors: int = DETECTORS_VERSION  # с какой версией детекторов снят снимок
    # С какого момента ведём историю каждого источника (для графика уровней)
    since: Mapping[str, datetime] = field(default_factory=dict)
    # Версии разбора, с которыми снят снимок (PARSER_VERSIONS); нет записи — версия 1
    parsers: Mapping[str, int] = field(default_factory=lambda: dict(PARSER_VERSIONS))
    # Какие МИДы вошли в сводный уровень страны; нет записи — снимок до появления поля
    coverage: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


EMPTY_STATE = State(advisories={}, consensus={})


def key(adv: Advisory) -> str:
    return f"{adv.source}:{adv.country}"


def text_flags(text: str) -> dict[SignalKind, str]:
    """{вид сигнала: фраза-основание} для фраз без отрицания."""
    found: dict[SignalKind, str] = {}
    for sentence in sentences(text):
        for kind, pattern in _COMPILED.items():
            if kind in found:
                continue
            for match in pattern.finditer(sentence):
                window = sentence[max(0, match.start() - _NEGATION_WINDOW) : match.start()]
                if not _NEGATION_RE.search(window):
                    found[kind] = truncate(sentence, EVIDENCE_MAX_LEN)
                    break
    return found


def coverage(advisories: Sequence[Advisory]) -> dict[str, tuple[str, ...]]:
    """{страна: источники с распознанным уровнем} — от этого состава зависит медиана."""
    found: dict[str, set[str]] = {}
    for a in advisories:
        if a.source != "easa" and a.reading.level is not None:
            found.setdefault(a.country, set()).add(a.source)
    return {country: tuple(sorted(sources)) for country, sources in found.items()}


def snapshot(advisories: Sequence[Advisory], consensus: Mapping[str, int | None]) -> State:
    return State(
        advisories={
            key(a): SnapshotEntry(
                level=a.reading.level,
                partial_level=a.reading.partial_level,
                has_partial=a.reading.has_partial,
                excerpt_hash=text_hash(a.excerpt),
                flags=tuple(sorted(text_flags(a.text))),
                excerpt=a.excerpt if a.source in WORDING_SOURCES else "",
            )
            for a in advisories
        },
        consensus=dict(consensus),
        coverage=coverage(advisories),
    )


def _signal(
    kind: SignalKind,
    adv: Advisory,
    strength: Strength,
    evidence: str,
    at: datetime,
    before: int | None = None,
    after: int | None = None,
    previous: str = "",
) -> Signal:
    return Signal(
        kind=kind,
        country=adv.country,
        source=adv.source,
        strength=strength,
        evidence=evidence,
        url=adv.url,
        detected_at=at,
        before=before,
        after=after,
        previous=previous,
    )


def parser_changed(prev: State) -> set[str]:
    """Источники, чей разбор поменялся с прошлого снимка: их переходы — не события."""
    if not prev.advisories:
        return set()
    return {src for src, ver in PARSER_VERSIONS.items() if prev.parsers.get(src, 1) != ver}


def detect(
    prev: State,
    advisories: Sequence[Advisory],
    consensus: Mapping[str, int | None],
    *,
    at: datetime,
) -> list[Signal]:
    """Сигналы перехода prev → текущее. Пустое prev (первый запуск) — без сигналов."""
    if not prev.advisories:
        return []
    signals: list[Signal] = []
    prev_has_easa = any(k.startswith("easa:") for k in prev.advisories)
    same_detectors = prev.detectors == DETECTORS_VERSION
    reparsed = parser_changed(prev)
    for adv in advisories:
        old = prev.advisories.get(key(adv))
        if adv.source == "easa":
            # Новый активный бюллетень по стране — событие; первый запуск EASA — нет
            if old is None and prev_has_easa:
                signals.append(
                    _signal(SignalKind.AIRSPACE, adv, Strength.MEDIUM, adv.raw_level, at)
                )
            continue
        if old is None:
            # Новая страна у источника — это не событие в мире, а расширение данных
            continue
        new_level = adv.reading.level
        # Смена разбора гасит только сигналы уровня: эвакуация и закрытие посольства
        # ловятся по тексту и от версии разбора уровней не зависят
        if (
            adv.source not in reparsed
            and old.level is not None
            and new_level is not None
            and new_level != old.level
        ):
            kind = SignalKind.LEVEL_UP if new_level > old.level else SignalKind.LEVEL_DOWN
            strength = Strength.MEDIUM if kind is SignalKind.LEVEL_UP else Strength.LOW
            signals.append(
                _signal(kind, adv, strength, adv.raw_level, at, before=old.level, after=new_level)
            )
        elif (
            adv.source in WORDING_SOURCES
            and adv.excerpt
            and text_hash(adv.excerpt) != old.excerpt_hash
        ):
            signals.append(
                _signal(
                    SignalKind.WORDING_CHANGED,
                    adv,
                    Strength.LOW,
                    adv.excerpt,
                    at,
                    previous=old.excerpt,
                )
            )
        for kind, evidence in text_flags(adv.text).items():
            if same_detectors and kind.value not in old.flags:
                signals.append(_signal(kind, adv, Strength.HIGH, evidence, at))
    covered = coverage(advisories)
    for country, level in consensus.items():
        old_level = prev.consensus.get(country)
        # МИД пропал из данных или вернулся — медиана сдвинулась из-за состава, а не решения
        # (17.12.2026: строка Эфиопии вернулась в таблицу Тайваня, «сводный 1 → 2»).
        # Настоящее повышение самого МИДа при этом всё равно даст level_up
        if country in prev.coverage and prev.coverage[country] != covered.get(country, ()):
            continue
        if old_level is not None and level is not None and level > old_level:
            signals.append(
                Signal(
                    kind=SignalKind.CONSENSUS_UP,
                    country=country,
                    source=None,
                    strength=Strength.HIGH,
                    evidence="",
                    url="",
                    detected_at=at,
                    before=old_level,
                    after=level,
                )
            )
    return signals


# Сбор идёт раз в час: уровень, который упал и вернулся за такое время, — сбой в ответе
# источника, а не два решения МИДа подряд
BLINK_WINDOW = timedelta(hours=3)


def drop_blinks(signals: Sequence[Signal]) -> list[Signal]:
    """Убирает пары «уровень изменился и быстро вернулся обратно» у одного источника и страны.

    ЭВРИСТИКА: настоящая отмена решения за BLINK_WINDOW тоже скроется. Сама история в
    changes.jsonl не меняется — фильтр только для показа.
    """
    level_kinds = (SignalKind.LEVEL_UP, SignalKind.LEVEL_DOWN)
    last: dict[tuple[str | None, str], int] = {}
    dropped: set[int] = set()
    for i in sorted(range(len(signals)), key=lambda n: signals[n].detected_at):
        sig = signals[i]
        if sig.kind not in level_kinds:
            continue
        pair = (sig.source, sig.country)
        j = last.pop(pair, None)
        if (
            j is not None
            and signals[j].before == sig.after
            and signals[j].after == sig.before
            and sig.detected_at - signals[j].detected_at <= BLINK_WINDOW
        ):
            dropped |= {i, j}
        else:
            last[pair] = i
    return [s for i, s in enumerate(signals) if i not in dropped]
