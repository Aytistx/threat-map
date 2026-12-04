"""Новая Зеландия, MFAT SafeTravel: список направлений + страница страны.

Уровни всех стран лежат JSON-ом в data-атрибуте страницы /destinations
(code — ISO alpha-2, adviceLevel — normal/low/medium/high/avoid). Со страницы
страны берём только выдержку (абзац «Overview») и пометку «with higher advice
levels in some areas». «normal» значит «No advice level at this time» — МИД
оценку не публикует, такие страны пропускаем, а не считаем спокойными.
"""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_nz
from threatmap.core.reasons import reason_tags
from threatmap.core.text import html_blocks, sentences, text_hash, truncate

BASE = "https://www.safetravel.govt.nz"
LIST_URL = BASE + "/destinations"

_DATA_ATTR_RE = re.compile(r'data-[a-z-]+="(\{[^"]*?adviceLevels[^"]*\})"')
_HIGHER_RE = re.compile(r"with higher advice levels in some areas", re.I)
_OVERVIEW_RE = re.compile(r"<h2>\s*Overview\s*</h2>(.*?)(?:<h2|$)", re.S | re.I)
NOT_COVERED = "normal"


def parse_index(page: str) -> list[dict[str, Any]]:
    """Записи списка направлений; пустой или неизвестный формат — ошибка источника."""
    for match in _DATA_ATTR_RE.finditer(page):
        try:
            data = json.loads(html.unescape(match.group(1)))
        except ValueError:
            continue
        items = data.get("data") if isinstance(data, dict) else None
        if isinstance(items, list) and items:
            return [i for i in items if isinstance(i, dict)]
    raise ValueError("NZ: на странице направлений нет данных с adviceLevel")


def parse_detail(page: str) -> tuple[bool, str, str]:
    """(есть ли более высокие уровни в отдельных районах, выдержка, весь текст Overview)."""
    higher = bool(_HIGHER_RE.search(page))
    match = _OVERVIEW_RE.search(page)
    blocks = html_blocks(match.group(1)) if match else []
    lead = " ".join(sentences(blocks[0])[:2]) if blocks else ""
    return higher, truncate(lead, EXCERPT_MAX_LEN) if lead else "", " ".join(blocks)


def _updated(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        # «27 July 2026» без времени — полночь UTC: точнее источник не даёт
        return datetime.strptime(value.strip(), "%d %B %Y").replace(tzinfo=UTC)
    except ValueError:
        return None


def detail_url(entry: dict[str, Any]) -> str | None:
    link = entry.get("link")
    href = link.get("href") if isinstance(link, dict) else None
    return BASE + href if isinstance(href, str) and href.startswith("/") else None


def parse(
    index: list[dict[str, Any]], *, details: dict[str, str | None], fetched_at: datetime
) -> ParseResult:
    advisories: list[Advisory] = []
    errors: list[str] = []
    for entry in index:
        code = str(entry.get("code", "")).upper()
        level_raw = entry.get("adviceLevel")
        if level_raw == NOT_COVERED or not code:
            continue
        if not re.fullmatch(r"[A-Z]{2}", code):
            errors.append(f"NZ: код не ISO alpha-2: {code!r}")
            continue
        url = detail_url(entry) or LIST_URL
        page = details.get(url)
        higher, excerpt, overview = parse_detail(page) if page else (False, "", "")
        reading = normalize_nz(level_raw, higher_in_some_areas=higher)
        if reading.level is None:
            errors.append(f"NZ: уровень не распознан у {code}: {level_raw!r}")
        text = f"{level_raw}\n{excerpt}"
        advisories.append(
            Advisory(
                source="nz",
                country=code,
                raw_level=str(level_raw) + (" + higher in some areas" if higher else ""),
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=url,
                published_at=_updated(entry.get("updatedDate")),
                fetched_at=fetched_at,
                excerpt=excerpt,
                reason_tags=reason_tags(excerpt),
                regions=regions.collect(regions.english_sentences(overview), whole=reading.level),
            )
        )
    return ParseResult(advisories=tuple(advisories), errors=tuple(errors))
