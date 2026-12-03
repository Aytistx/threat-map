"""Канада, Global Affairs: GET data.international.gc.ca/travel-voyage/index-updated.json.

Ключи уже ISO alpha-2, уровень 0..3 готовый. Записи вроде «PT-20» (Азоры) —
регионы, не страны: пропускаем без ошибки.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_ca
from threatmap.core.text import collapse_ws, text_hash, truncate

URL = "https://data.international.gc.ca/travel-voyage/index-updated.json"
PAGE_URL = "https://travel.gc.ca/destinations/{slug}"

# Правка без смысла — не повод показывать её как «почему»
_NOISE_UPDATE_TYPES = frozenset({"editorial change"})


def _published(entry: dict[str, Any]) -> datetime | None:
    stamp = entry.get("date-published")
    value = stamp.get("asp") if isinstance(stamp, dict) else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def parse(raw: Any, *, fetched_at: datetime) -> ParseResult:
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, dict) or not data:
        raise ValueError("CA: в ответе нет непустого data")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for key, entry in data.items():
        if not re.fullmatch(r"[A-Z]{2}", key):
            continue
        if not isinstance(entry, dict):
            errors.append(f"CA: запись {key} не объект")
            continue
        eng_raw = entry.get("eng")
        eng: dict[str, Any] = eng_raw if isinstance(eng_raw, dict) else {}
        reading = normalize_ca(
            entry.get("advisory-state"),
            has_regional_advisory=bool(entry.get("has-regional-advisory")),
        )
        if reading.level is None:
            errors.append(f"CA: уровень не распознан у {key}: {entry.get('advisory-state')!r}")
        advisory_text = collapse_ws(str(eng.get("advisory-text", "")))
        update_type = collapse_ws(str(entry.get("recent-updates-type", "")))
        update = collapse_ws(str(eng.get("recent-updates", "")))
        excerpt = advisory_text
        if update and update_type.lower() not in _NOISE_UPDATE_TYPES:
            excerpt = f"{advisory_text}. {update}" if advisory_text else update
        slug = str(eng.get("url-slug", "")).strip()
        url = PAGE_URL.format(slug=slug) if slug else "https://travel.gc.ca/travelling/advisories"
        text = f"{advisory_text}\n{update}"
        advisories.append(
            Advisory(
                source="ca",
                country=key,
                raw_level=advisory_text or str(entry.get("advisory-state")),
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=url,
                published_at=_published(entry),
                fetched_at=fetched_at,
                excerpt=truncate(excerpt, EXCERPT_MAX_LEN) if excerpt else "",
            )
        )
    return ParseResult(advisories=tuple(advisories), errors=tuple(errors))
