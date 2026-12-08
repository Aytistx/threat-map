"""Карта районов: фразы МИДов о районах → провинции (чисто, без I/O).

Фраза «FCDO advises against all travel to within 10km of the border with Syria» сама по себе
не говорит, какие это провинции, — сопоставление сделано вручную (config/districts.json)
и потому ЭВРИСТИКА. Ручная привязка устаревает, когда МИД меняет текст, поэтому:

- правило узнаёт свою фразу по началу текста (match);
- если у МИДа появилась фраза без правила или фраза правила пропала, районы этого МИДа
  по стране не рисуются (stale) — лучше пробел на карте, чем устаревшая граница.

Уровень района берётся из текущей фразы (core/regions.py), а не из правила: смена уровня
без смены текста района карту не ломает.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from threatmap.core.models import RegionNote
from threatmap.core.text import collapse_ws

FULL, PART = "full", "part"


@dataclass(frozen=True, slots=True)
class Rule:
    src: str
    match: str  # начало фразы МИДа
    provinces: Mapping[str, str]  # код ISO 3166-2 → full (вся провинция) / part (часть)
    skip: str = ""  # фраза известна, но на провинции не ложится (почему)


@dataclass(frozen=True, slots=True)
class ProvinceMark:
    src: str
    level: int
    part: bool


def _norm(text: str) -> str:
    return collapse_ws(text).casefold()


def rules_from_config(raw: Mapping[str, Any]) -> dict[str, tuple[Rule, ...]]:
    """config/districts.json → {ISO страны: правила}. Ошибка в конфиге — исключение, не тишина."""
    out: dict[str, tuple[Rule, ...]] = {}
    for iso, items in raw["countries"].items():
        rules = []
        for item in items:
            provinces = dict(item.get("provinces", {}))
            skip = str(item.get("skip", ""))
            if bool(provinces) == bool(skip):
                raise ValueError(f"{iso}/{item['src']}: нужно либо provinces, либо skip")
            bad = {
                c: s
                for c, s in provinces.items()
                if s not in (FULL, PART) or not c.startswith(iso + "-")
            }
            if bad:
                raise ValueError(f"{iso}/{item['src']}: неверные провинции {bad}")
            rules.append(Rule(src=item["src"], match=item["match"], provinces=provinces, skip=skip))
        out[iso] = tuple(rules)
    return out


def _match(note: RegionNote, rules: Sequence[Rule]) -> Rule | None:
    text = _norm(note.text)
    found = [r for r in rules if text.startswith(_norm(r.match))]
    # Два правила на одну фразу — ошибка конфига: какое из них верно, неизвестно
    return found[0] if len(found) == 1 else None


def build(
    rules: Sequence[Rule], notes_by_src: Mapping[str, Iterable[RegionNote]]
) -> dict[str, Any]:
    """Провинции страны с уровнями по МИДам + список МИДов, чья привязка устарела.

    notes_by_src — только МИДы, ответившие в этом запуске: упавший источник не делает
    привязку «устаревшей», его районы просто не рисуются.
    """
    marks: dict[str, list[ProvinceMark]] = {}
    stale: list[str] = []
    for src in sorted(notes_by_src):
        own = [r for r in rules if r.src == src]
        notes = list(notes_by_src[src])
        if not own and not notes:
            continue
        pairs = [(n, _match(n, own)) for n in notes]
        used = {id(r) for _, r in pairs if r is not None}
        if any(r is None for _, r in pairs) or any(id(r) not in used for r in own):
            stale.append(src)
            continue
        for note, rule in pairs:
            assert rule is not None
            for code, scope in rule.provinces.items():
                marks.setdefault(code, []).append(
                    ProvinceMark(src=src, level=note.level, part=scope == PART)
                )
    provinces = {}
    for code, raw_items in sorted(marks.items()):
        # Несколько фраз одного МИДа про одну провинцию (у Германии по Египту Северный
        # Синай в трёх фразах) — одна отметка: строжайший уровень, «часть» — если все про часть
        by_src: dict[str, ProvinceMark] = {}
        for m in raw_items:
            cur = by_src.get(m.src)
            stricter = cur is None or m.level > cur.level
            if stricter or (cur is not None and m.level == cur.level and not m.part):
                by_src[m.src] = m
        items = list(by_src.values())
        top = max(m.level for m in items)
        # Провинция целиком — если хоть один МИД со строжайшим уровнем говорит о всей
        provinces[code] = {
            "level": top,
            "part": all(m.part for m in items if m.level == top),
            "by": [
                {"src": m.src, "level": m.level, "part": m.part}
                for m in sorted(items, key=lambda m: (-m.level, m.src))
            ],
        }
    return {"provinces": provinces, "stale": stale}
