"""Госдеп США: GET cadataapi.state.gov/api/TravelAdvisories (JSON-массив, без ключа).

Коды в поле Category — FIPS 10-4, не ISO, поэтому страну берём из слага ссылки
(destination.<iso3>.html), а редкие ссылки другого вида — из таблицы overrides.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN, merge_by_country
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_us
from threatmap.core.reasons import reason_tags, us_reason_clause
from threatmap.core.text import html_to_text, sentences, text_hash, truncate

URL = "https://cadataapi.state.gov/api/TravelAdvisories"

_ISO3_SLUG_RE = re.compile(r"destination\.([a-z]{3})\.html")
_PAGE_SLUG_RE = re.compile(r"/([a-z0-9-]+)\.html")
_TITLE_LEVEL_RE = re.compile(r"\bLevel\s+\d.*$", re.IGNORECASE)
# Ключевая фраза Госдепа начинается с самой рекомендации; служебное «Reissued…» её не заменяет
_LEAD_RE = re.compile(r"^(?:Exercise|Reconsider|Do not travel)\b", re.IGNORECASE)


def lead_sentence(text: str) -> str:
    parts = sentences(text)
    for sentence in parts:
        if _LEAD_RE.match(sentence):
            return sentence
    return parts[0] if parts else ""


def _countries_for(
    link: str, iso3_to_iso2: Mapping[str, str], overrides: Mapping[str, Sequence[str]]
) -> list[str] | None:
    match = _ISO3_SLUG_RE.search(link)
    if match:
        iso2 = iso3_to_iso2.get(match.group(1).upper())
        return [iso2] if iso2 else None
    page = _PAGE_SLUG_RE.search(link)
    if page and page.group(1) in overrides:
        return list(overrides[page.group(1)])
    return None


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def parse(
    raw: Any,
    *,
    fetched_at: datetime,
    iso3_to_iso2: Mapping[str, str],
    overrides: Mapping[str, Sequence[str]],
) -> ParseResult:
    # Пустой или не-массив — сбой источника, а не «везде спокойно»
    if not isinstance(raw, list) or not raw:
        raise ValueError("US: ожидался непустой JSON-массив")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            errors.append(f"US: запись не объект: {entry!r:.80}")
            continue
        title = str(entry.get("Title", ""))
        link = str(entry.get("Link", ""))
        countries = _countries_for(link, iso3_to_iso2, overrides)
        if countries is None:
            errors.append(f"US: страна не сопоставлена: {title!r} {link}")
            continue
        reading = normalize_us(title)
        if reading.level is None:
            errors.append(f"US: уровень не распознан: {title!r}")
        text = html_to_text(str(entry.get("Summary", "")))
        lead = lead_sentence(text)
        level_match = _TITLE_LEVEL_RE.search(title)
        for country in countries:
            advisories.append(
                Advisory(
                    source="us",
                    country=country,
                    raw_level=level_match.group(0) if level_match else title,
                    reading=reading,
                    text=text,
                    text_hash=text_hash(text),
                    url=link,
                    published_at=_parse_dt(entry.get("Updated")),
                    fetched_at=fetched_at,
                    excerpt=truncate(lead, EXCERPT_MAX_LEN) if lead else "",
                    reason_tags=reason_tags(us_reason_clause(lead)),
                    regions=regions.collect(regions.english_sentences(text), whole=reading.level),
                )
            )
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
