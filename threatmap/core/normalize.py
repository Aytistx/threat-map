"""Приведение уровней каждого источника к общей шкале 0..3.

Соответствие шкал разных МИДов — эвристика (см. ТЗ). Принцип строгости:
непонятный вход даёт level=None, а не 0 — «не распознали» не равно «спокойно».

Великобритания и Германия структурно не различают уровни 0 и 1: без
предупреждений у них всегда 0. Это известное смещение, его видно в UI рядом
с исходными уровнями.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from threatmap.core.models import MAX_LEVEL, MIN_LEVEL, LevelReading

_US_LEVEL_RE = re.compile(r"\bLevel\s+([1-4])\b", re.IGNORECASE)

# details.alert_status из GOV.UK Content API: (уровень, только часть страны)
_UK_ALERT_STATUS: dict[str, tuple[int, bool]] = {
    "avoid_all_travel_to_whole_country": (3, False),
    "avoid_all_but_essential_travel_to_whole_country": (2, False),
    "avoid_all_travel_to_parts": (3, True),
    "avoid_all_but_essential_travel_to_parts": (2, True),
}


def _combine(whole: int, parts: int | None) -> LevelReading:
    # Региональное предупреждение не ниже общего ничего не добавляет к картине
    if parts is None or parts <= whole:
        return LevelReading(level=whole)
    return LevelReading(level=whole, partial_level=parts, has_partial=True)


def normalize_us(title: str) -> LevelReading:
    """Госдеп: «Level N: …» в заголовке, N=1..4 → 0..3."""
    match = _US_LEVEL_RE.search(title)
    if match is None:
        return LevelReading(level=None)
    return LevelReading(level=int(match.group(1)) - 1)


def normalize_uk(alert_status: Sequence[str]) -> LevelReading:
    """FCDO: список кодов alert_status; пустой список = предупреждений нет."""
    # str — тоже Sequence[str]; без проверки строка разобралась бы посимвольно
    if isinstance(alert_status, str):
        raise TypeError("alert_status должен быть списком кодов, а не строкой")
    whole = MIN_LEVEL
    parts: int | None = None
    for status in alert_status:
        mapped = _UK_ALERT_STATUS.get(status)
        if mapped is None:
            return LevelReading(level=None)
        level, is_partial = mapped
        if is_partial:
            parts = level if parts is None else max(parts, level)
        else:
            whole = max(whole, level)
    return _combine(whole, parts)


def normalize_de(
    *,
    warning: bool,
    partial_warning: bool,
    situation_warning: bool,
    situation_part_warning: bool,
    text_partial_advice: bool = False,
    text_whole_advice: bool = False,
) -> LevelReading:
    """Auswärtiges Amt: четыре флага из /opendata/travelwarning.

    warning — Reisewarnung (3), situationWarning — «von Reisen wird abgeraten» (2);
    *Part*-варианты — то же для части страны.

    Сверено 08.12.2026 на всех 200 странах: situation-флаги не выставлены ни у кого,
    а «von Reisen wird (dringend) abgeraten» AA пишет только текстом — в том числе на всю
    страну (Куба, Катар, Кувейт, Бахрейн, ОАЭ, КНДР). Поэтому текст читается так же, как флаг:
    text_whole_advice — на всю страну, text_partial_advice — на её часть (Мексика,
    Приднестровье). Обе — ЭВРИСТИКА по фразам, см. adapters/de_aa.py.
    """
    if warning:
        whole = MAX_LEVEL
    elif situation_warning or text_whole_advice:
        whole = 2
    else:
        whole = MIN_LEVEL
    if partial_warning:
        parts: int | None = MAX_LEVEL
    elif situation_part_warning or text_partial_advice:
        parts = 2
    else:
        parts = None
    return _combine(whole, parts)


def normalize_ca(advisory_state: object, *, has_regional_advisory: bool) -> LevelReading:
    """Канада: advisory-state уже 0..3; уровень региональных в индексе не указан."""
    if (
        isinstance(advisory_state, bool)
        or not isinstance(advisory_state, int)
        or not MIN_LEVEL <= advisory_state <= MAX_LEVEL
    ):
        return LevelReading(level=None)
    # При максимальном общем уровне регионам некуда быть выше
    has_partial = has_regional_advisory and advisory_state < MAX_LEVEL
    return LevelReading(level=advisory_state, has_partial=has_partial)


_NL_COLORS = {"groen": 0, "geel": 1, "oranje": 2, "rood": 3}


def normalize_nl(whole_color: str | None, colors: Sequence[str]) -> LevelReading:
    """Нидерланды: кодовые цвета groen/geel/oranje/rood → 0..3 (шкалы совпадают по смыслу).

    whole_color — цвет «для всей страны / для остальной части страны», если он
    назван явно; colors — все упомянутые цвета. Без явного общего цвета берём
    самый мягкий из упомянутых (ЭВРИСТИКА: строгие цвета МИД обычно даёт
    районам), самый строгий уходит в региональный.
    """
    if isinstance(colors, str):
        raise TypeError("colors должен быть списком цветов, а не строкой")
    levels = [_NL_COLORS.get(c) for c in colors]
    if not levels or any(lvl is None for lvl in levels):
        return LevelReading(level=None)
    known = [lvl for lvl in levels if lvl is not None]
    if whole_color is not None:
        whole = _NL_COLORS.get(whole_color)
        if whole is None:
            return LevelReading(level=None)
    else:
        whole = min(known)
    return _combine(whole, max(known))


# adviceLevel из списка SafeTravel; «normal» — «No advice level at this time»,
# это отсутствие оценки, а не «обычные меры», поэтому в таблицу не входит
_NZ_LEVELS = {"low": 0, "medium": 1, "high": 2, "avoid": 3}


def normalize_nz(advice_level: object, *, higher_in_some_areas: bool) -> LevelReading:
    """Новая Зеландия: low/medium/high/avoid → 0..3; уровень регионов на странице не указан."""
    level = _NZ_LEVELS.get(advice_level) if isinstance(advice_level, str) else None
    if level is None:
        return LevelReading(level=None)
    return LevelReading(level=level, has_partial=higher_in_some_areas and level < MAX_LEVEL)


# Финляндия: фраза-уровень из списка um.fi. «Poistu välittömästi maasta» (покиньте
# страну немедленно) строже «не ехать», но выше 3 шкалы нет — тоже 3
_FI_LEVELS = {
    "noudata tavanomaista varovaisuutta": 0,
    "noudata erityistä varovaisuutta": 1,
    "vältä tarpeetonta matkustamista": 2,
    "vältä kaikkea matkustamista": 3,
    "poistu välittömästi maasta": 3,
}


def normalize_fi(phrase: str) -> LevelReading:
    """Финляндия, um.fi: стандартная фраза уровня; региональных уровней список не даёт."""
    level = _FI_LEVELS.get(" ".join(phrase.lower().split()))
    return LevelReading(level=level)


# Тайвань (BOCA): цвет строки таблицы — серый «提醒» (обычные меры), жёлтый,
# оранжевый «避免前往» (избегать поездок), красный «儘速離境» (срочно покинуть)
_TW_LEVELS = {"gray": 0, "yellow": 1, "orange": 2, "red": 3}


def normalize_tw(whole: str | None, regions: Sequence[str]) -> LevelReading:
    """Тайвань: цвет строки страны и строк её регионов.

    Без строки на всю страну общий уровень — самый мягкий из региональных
    (ЭВРИСТИКА, как у Нидерландов), самый строгий уходит в региональный.
    """
    if isinstance(regions, str):
        raise TypeError("regions должен быть списком цветов, а не строкой")
    region_levels = [_TW_LEVELS.get(c) for c in regions]
    whole_level = _TW_LEVELS.get(whole) if whole is not None else None
    if (whole is not None and whole_level is None) or any(lvl is None for lvl in region_levels):
        return LevelReading(level=None)
    known = [lvl for lvl in region_levels if lvl is not None]
    if whole_level is None:
        if not known:
            return LevelReading(level=None)
        whole_level = min(known)
    return _combine(whole_level, max(known) if known else None)


def normalize_at(stufe: int | None, *, regional: bool, rest: int | None) -> LevelReading:
    """Австрия, BMEIA: Sicherheitsstufe 1..4 → 0..3 (шкалы совпадают по смыслу).

    regional — высшая ступень действует только для регионов («(regional)»), rest —
    ступень «для остальной страны», если её удалось найти в тексте. Без неё общий
    уровень регионального предупреждения неизвестен — берём на ступень ниже
    (ЭВРИСТИКА: так BMEIA обычно и описывает остальную страну).
    """
    if stufe is None or not 1 <= stufe <= 4:
        return LevelReading(level=None)
    top = stufe - 1
    if not regional:
        return LevelReading(level=top)
    known_rest = rest is not None and 1 <= rest <= 4
    whole = rest - 1 if known_rest and rest is not None else max(top - 1, MIN_LEVEL)
    return _combine(whole, top)


# Япония: 危険レベル1 «十分注意» ≈ повышенная осторожность, 2 «不要不急の渡航は止めて»,
# 3 «渡航中止勧告» (не ехать), 4 «退避勧告» (уехать) — строже 3 шкалы нет
_JP_LEVELS = {1: 1, 2: 2, 3: 3, 4: 3}


def normalize_jp(flags: Sequence[int], *, nationwide: int | None) -> LevelReading:
    """Япония: какие 危険レベル действуют где-то в стране + уровень «на всю страну» (全土).

    Флаги не говорят, покрыта ли вся страна: без явного «全土» общий уровень — 0
    (ЭВРИСТИКА: у МИД Японии уровни почти всегда региональные), а самый строгий
    флаг уходит в региональный. Нет флагов — МИД особых рисков не выделяет: 0.
    """
    if isinstance(flags, str):
        raise TypeError("flags должен быть списком уровней")
    if any(f not in _JP_LEVELS for f in flags) or (
        nationwide is not None and nationwide not in _JP_LEVELS
    ):
        return LevelReading(level=None)
    top = max((_JP_LEVELS[f] for f in flags), default=MIN_LEVEL)
    whole = _JP_LEVELS[nationwide] if nationwide is not None else MIN_LEVEL
    return _combine(whole, top)


# --- уровни отдельных фраз о районах (core/regions.py) ---
# Английские глаголы Госдепа/SafeTravel/FCDO и немецкие AA — по смыслу их общих шкал
_PHRASE_LEVELS = {
    "do not travel": 3,
    "avoid all travel": 3,
    "all travel": 3,  # FCDO «advises against all travel to»
    "reconsider travel": 2,
    "avoid non-essential travel": 2,
    "all but essential travel": 2,  # FCDO
    "gewarnt": 3,  # AA «Vor Reisen … wird gewarnt»
    "abgeraten": 2,  # AA «Von Reisen … wird (dringend) abgeraten»
}


def phrase_level(phrase: str) -> int | None:
    """Уровень стандартной фразы МИДа о районе; неизвестная фраза — None."""
    return _PHRASE_LEVELS.get(" ".join(phrase.lower().split()))


def nl_color_level(color: str) -> int | None:
    return _NL_COLORS.get(color.lower())


def tw_color_level(color: str) -> int | None:
    return _TW_LEVELS.get(color)


def jp_level(level: int) -> int | None:
    return _JP_LEVELS.get(level)


def at_level(stufe: int) -> int | None:
    """Sicherheitsstufe 1..4 → 0..3."""
    return stufe - 1 if 1 <= stufe <= 4 else None


def merge_readings(readings: Sequence[LevelReading]) -> LevelReading:
    """Несколько записей одного источника про одну страну (Газа + Западный берег → PS).

    Записи описывают части страны, поэтому общий уровень — минимум, а максимум
    уходит в региональный. Нераспознанные записи пропускаются.
    """
    known = [r for r in readings if r.level is not None]
    if not known:
        has_partial = any(r.has_partial for r in readings)
        return LevelReading(level=None, has_partial=has_partial)
    whole = min(r.level for r in known if r.level is not None)
    peaks = [r.partial_level if r.partial_level is not None else r.level for r in known]
    top = max(p for p in peaks if p is not None)
    if top > whole:
        return LevelReading(level=whole, partial_level=top, has_partial=True)
    # Регионы с неизвестным уровнем (Канада) сохраняют пометку
    return LevelReading(level=whole, has_partial=any(r.has_partial for r in known))
