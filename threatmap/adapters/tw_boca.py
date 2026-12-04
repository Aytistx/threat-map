"""Тайвань, BOCA (Бюро консульских дел МИД): таблица «國外旅遊警示分級表».

Одна страница: строка на страну и отдельные строки на её регионы. Цвет уровня —
CSS-класс квадратика (grayblock/yellowblock/orangeblock/redblock), страна —
английский id ссылки («Thailand»). ЭВРИСТИКА: первая строка страны — уровень на
всю страну, следующие с тем же id — регионы. Выдержки нет, только уровень и ссылка.
Китайские названия регионов не публикуем (не переводятся), они видны по ссылке.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_tw, tw_color_level
from threatmap.core.text import collapse_ws, text_hash

URL = "https://www.boca.gov.tw/sp-trwa-list-1-html"
BASE = "https://www.boca.gov.tw"

_ROW_RE = re.compile(
    r'<td data-title="國家">\s*<a href="([^"]+)" title="[^"]*" id="([^"]*)">[^<]*</a>\s*</td>\s*'
    r'<td data-title="國家地區">([^<]*)</td>\s*<td data-title="最新警示分級">\s*'
    r'<span class="square (\w+?)block"></span>([^<]*)</td>',
    re.S,
)
# Регион другой страны, вынесенный отдельной строкой со своим id
REGION_OF = {"Somaliland": "SO"}


@dataclass
class _Country:
    url: str
    whole: str | None = None
    whole_label: str = ""
    regions: list[str] = field(default_factory=list)
    region_names: list[str] = field(default_factory=list)


def country_code(row_id: str, name_to_iso2: Mapping[str, str]) -> str | None:
    return REGION_OF.get(row_id) or name_to_iso2.get(row_id.replace("_", " ").strip())


def parse(page: str, *, name_to_iso2: Mapping[str, str], fetched_at: datetime) -> ParseResult:
    rows = _ROW_RE.findall(page)
    if not rows:
        raise ValueError("TW: в таблице нет строк уровней")
    countries: dict[str, _Country] = {}
    errors: list[str] = []
    seen_ids: set[str] = set()
    for href, row_id, region_name, color, label in rows:
        code = country_code(row_id, name_to_iso2)
        if code is None:
            errors.append(f"TW: страна не сопоставлена: {row_id!r}")
            continue
        entry = countries.setdefault(code, _Country(url=BASE + href))
        if row_id in seen_ids or row_id in REGION_OF:
            entry.regions.append(color)
            entry.region_names.append(collapse_ws(region_name))
        else:
            seen_ids.add(row_id)
            entry.whole, entry.whole_label, entry.url = color, collapse_ws(label), BASE + href
    advisories: list[Advisory] = []
    for code, entry in sorted(countries.items()):
        reading = normalize_tw(entry.whole, entry.regions)
        if reading.level is None:
            errors.append(f"TW: уровень не распознан у {code}: {entry.whole!r} {entry.regions}")
        text = f"{entry.whole}|{'/'.join(entry.regions)}"
        advisories.append(
            Advisory(
                source="tw",
                country=code,
                raw_level=entry.whole_label or "/".join(entry.regions),
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=entry.url,
                published_at=None,
                fetched_at=fetched_at,
                regions=regions.collect(
                    zip(
                        (tw_color_level(c) for c in entry.regions),
                        entry.region_names,
                        strict=True,
                    ),
                    whole=reading.level,
                ),
            )
        )
    return ParseResult(advisories=tuple(advisories), errors=tuple(errors))
