"""Финляндия, Ulkoministeriö: список маткустустиедотте um.fi/matkustustiedotteet.

Одна страница на все страны: ISO alpha-2 прямо в ссылке (/c/DZ), под ней —
стандартная фраза уровня и дата. Выдержки нет (только уровень и ссылка);
региональные оговорки список не показывает.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime

from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_fi
from threatmap.core.text import collapse_ws, text_hash

URL = "https://um.fi/matkustustiedotteet"

_ITEM_RE = re.compile(
    r'<a href="(https://um\.fi/matkustustiedote/-/c/([A-Z]{2}))"[^>]*>[^<]*</a></h2>\s*'
    r"(?:<p>(.*?)</p>)?\s*<div class=\"meta\">\s*<span class=\"date\">([^<]*)</span>",
    re.S,
)


def _date(value: str) -> datetime | None:
    try:
        return datetime.strptime(value.strip(), "%d.%m.%Y").replace(tzinfo=UTC)
    except ValueError:
        return None


def parse(page: str, *, fetched_at: datetime) -> ParseResult:
    items = _ITEM_RE.findall(page)
    if not items:
        raise ValueError("FI: на странице нет записей маткустустиедотте")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for url, code, phrase_html, date in items:
        phrase = collapse_ws(html.unescape(re.sub(r"<[^>]+>", " ", phrase_html)))
        reading = normalize_fi(phrase)
        if reading.level is None:
            errors.append(f"FI: уровень не распознан у {code}: {phrase!r}")
        advisories.append(
            Advisory(
                source="fi",
                country=code,
                raw_level=phrase or "—",
                reading=reading,
                text=phrase,
                text_hash=text_hash(phrase),
                url=url,
                published_at=_date(date),
                fetched_at=fetched_at,
            )
        )
    return ParseResult(advisories=tuple(advisories), errors=tuple(errors))
