"""Великобритания, FCDO: GOV.UK Content API.

Индекс /api/content/foreign-travel-advice даёт список стран (без уровней),
уровень — в details.alert_status страницы страны. ISO у FCDO нет: страна
определяется по слагу через config/countries.json (uk_slug_to_iso2).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN, merge_by_country
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_uk
from threatmap.core.reasons import reason_tags
from threatmap.core.text import html_blocks, html_to_text, text_hash, truncate

INDEX_URL = "https://www.gov.uk/api/content/foreign-travel-advice"
COUNTRY_API = "https://www.gov.uk/api/content/foreign-travel-advice/{slug}"
PAGE_URL = "https://www.gov.uk/foreign-travel-advice/{slug}"

_WARNINGS_PART = "warnings-and-insurance"
_ADVICE_RE = re.compile(r"^FCDO advises against", re.IGNORECASE)
# Типовая фраза про страховку есть у всех стран и ничего не объясняет
_BOILERPLATE_RE = re.compile(
    r"travel insurance could be invalidated|^Before you travel$|No travel can be guaranteed safe",
    re.I,
)
_SLUG_RE = re.compile(r"^[a-z0-9-]+$")
_RAW_LABELS = {
    "avoid_all_travel_to_whole_country": "Advise against all travel",
    "avoid_all_but_essential_travel_to_whole_country": "Advise against all but essential travel",
    "avoid_all_travel_to_parts": "Advise against all travel to parts",
    "avoid_all_but_essential_travel_to_parts": "Advise against all but essential travel to parts",
}


@dataclass(frozen=True, slots=True)
class IndexEntry:
    slug: str
    updated: str  # public_updated_at — по нему можно не перекачивать неизменившиеся страны


def parse_index(raw: Any) -> list[IndexEntry]:
    children = raw.get("links", {}).get("children") if isinstance(raw, dict) else None
    if not isinstance(children, list) or not children:
        raise ValueError("UK: в индексе нет links.children")
    entries: list[IndexEntry] = []
    for child in children:
        country = child.get("details", {}).get("country", {}) if isinstance(child, dict) else {}
        slug = country.get("slug") if isinstance(country, dict) else None
        if isinstance(slug, str) and _SLUG_RE.match(slug):
            entries.append(IndexEntry(slug=slug, updated=str(child.get("public_updated_at", ""))))
    return entries


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def warnings_excerpt(blocks: Sequence[str]) -> str:
    """Формулировки «FCDO advises against…», а если их нет — первый содержательный абзац."""
    advice = [b for b in blocks if _ADVICE_RE.match(b)]
    # Заголовок «FCDO advises against all travel to Russia» повторяет начало следующей фразы
    advice = [b for i, b in enumerate(advice) if not any(o.startswith(b) for o in advice[i + 1 :])]
    if advice:
        return " ".join(b if b[-1] in ".:!?;," else b + "." for b in advice[:3])
    for block in blocks:
        if len(block) > 60 and not _BOILERPLATE_RE.search(block):
            return block
    return ""


def parse_country(
    raw: Any, *, slug: str, iso: Sequence[str], fetched_at: datetime
) -> list[Advisory]:
    details = raw.get("details") if isinstance(raw, dict) else None
    if not isinstance(details, dict) or not isinstance(details.get("alert_status"), list):
        raise ValueError(f"UK {slug}: нет details.alert_status")
    statuses = [str(s) for s in details["alert_status"]]
    reading = normalize_uk(statuses)
    parts_raw = details.get("parts")
    parts: list[Any] = parts_raw if isinstance(parts_raw, list) else []
    warnings = next(
        (p for p in parts if isinstance(p, dict) and p.get("slug") == _WARNINGS_PART), None
    )
    body = str(warnings.get("body", "")) if warnings else ""
    blocks = html_blocks(body)
    excerpt = warnings_excerpt(blocks)
    notes = regions.collect(regions.uk_blocks(blocks), whole=reading.level)
    text = html_to_text(body)
    raw_level = "; ".join(_RAW_LABELS.get(s, s) for s in statuses) or "No FCDO travel warnings"
    return [
        Advisory(
            source="uk",
            country=code,
            raw_level=raw_level,
            reading=reading,
            text=text,
            text_hash=text_hash(text),
            url=PAGE_URL.format(slug=slug),
            published_at=_parse_dt(raw.get("public_updated_at")),
            fetched_at=fetched_at,
            excerpt=truncate(excerpt, EXCERPT_MAX_LEN) if excerpt else "",
            reason_tags=reason_tags(excerpt),
            regions=notes,
        )
        for code in iso
    ]


def parse(
    index_raw: Any,
    *,
    countries: Mapping[str, Any],
    slug_to_iso2: Mapping[str, Sequence[str]],
    fetched_at: datetime,
) -> ParseResult:
    """countries: ответы страниц по слагу; отсутствующие — ошибка, а не уровень 0."""
    advisories: list[Advisory] = []
    errors: list[str] = []
    for entry in parse_index(index_raw):
        iso = slug_to_iso2.get(entry.slug)
        if iso is None:
            errors.append(f"UK: слаг не сопоставлен с ISO: {entry.slug}")
            continue
        raw = countries.get(entry.slug)
        if raw is None:
            errors.append(f"UK: нет ответа для {entry.slug}")
            continue
        try:
            advisories.extend(parse_country(raw, slug=entry.slug, iso=iso, fetched_at=fetched_at))
        except ValueError as exc:
            errors.append(str(exc))
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
