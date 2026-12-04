"""Нидерланды, Ministerie van Buitenlandse Zaken: open data API NederlandWereldwijd.

Официальный открытый API (без ключа, лицензия CC-0). Отдельного поля с цветом
нет (поле classification «больше не поддерживается»), поэтому цвет берём из
стандартной фразы раздела «In het kort»: «De kleurcode van het reisadvies …
is groen/geel/oranje/rood». Фразы шаблонные, но это разбор текста — ЭВРИСТИКА.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN, merge_by_country
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_nl
from threatmap.core.text import html_to_text, sentences, text_hash, truncate

LIST_URL = (
    "https://opendata.nederlandwereldwijd.nl/v2/sources/nederlandwereldwijd/infotypes/"
    "traveladvice?output=json&offset={offset}&rows={rows}"
)
# Максимум API — 200 записей за запрос; направлений больше, поэтому листаем offset
PAGE_ROWS = 200
MAX_PAGES = 5

_COLOR_RE = re.compile(r"\b(groen|geel|oranje|rood)\b", re.IGNORECASE)
# «Voor de rest van X geldt kleurcode geel» / «… is rood (behalve …)» — цвет всей страны
_REST_RE = re.compile(r"\brest van\b[^.]*?\bkleurcode (groen|geel|oranje|rood)\b", re.I)
_EXCEPT_RE = re.compile(r"\bis (groen|geel|oranje|rood) \(behalve\b", re.I)


def colors_from_intro(text: str) -> tuple[str | None, list[str]]:
    """(явный цвет всей страны или None, все цвета из фраз про kleurcode)."""
    found: list[str] = []
    for sentence in sentences(text):
        if "kleurcode" in sentence.lower():
            found += [c.lower() for c in _COLOR_RE.findall(sentence)]
    whole = _REST_RE.search(text) or _EXCEPT_RE.search(text)
    return (whole.group(1).lower() if whole else None), list(dict.fromkeys(found))


def _excerpt(text: str) -> str:
    # «In het kort» — заголовок, не содержание; дальше первое-второе предложение
    body = re.sub(r"^\s*In het kort\s*", "", text)
    return truncate(" ".join(sentences(body)[:2]), EXCERPT_MAX_LEN)


def _modified(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def parse(raw: Any, *, fetched_at: datetime, iso3_to_iso2: Mapping[str, str]) -> ParseResult:
    if not isinstance(raw, list) or not raw:
        raise ValueError("NL: ожидался непустой JSON-массив")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            errors.append(f"NL: запись не объект: {entry!r:.80}")
            continue
        iso3 = str(entry.get("isocode", "")).upper()
        # Саба и Синт-Эстатиус приходят как BQ-SA / BQ-SE — это Карибские Нидерланды (BQ)
        country = "BQ" if iso3.startswith("BQ-") else iso3_to_iso2.get(iso3)
        if country is None:
            errors.append(f"NL: страна не сопоставлена: {iso3!r} {entry.get('location')!r}")
            continue
        text = html_to_text(str(entry.get("introduction", "")))
        whole, colors = colors_from_intro(text)
        reading = normalize_nl(whole, colors)
        if reading.level is None:
            errors.append(f"NL: цвет не распознан у {iso3}: {text[:120]!r}")
        raw_level = (
            "kleurcode " + "/".join(colors) if colors else str(entry.get("classification", ""))
        )
        advisories.append(
            Advisory(
                source="nl",
                country=country,
                raw_level=raw_level,
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=str(entry.get("canonical") or "https://www.nederlandwereldwijd.nl/reisadvies"),
                published_at=_modified(entry.get("lastmodified")),
                fetched_at=fetched_at,
                excerpt=_excerpt(text),
                regions=regions.collect(regions.dutch_sentences(text), whole=reading.level),
            )
        )
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
