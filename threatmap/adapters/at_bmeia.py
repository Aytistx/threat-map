"""Австрия, BMEIA: «Länder A bis Z» + страница каждой страны.

Список даёт ссылку и ISO alpha-2 (по имени файла флага csm_<iso2>_…). На странице
страны в боковой колонке — «Sicherheitsstufe N» или «Sicherheitsstufe N (regional)»;
выдержка и уровень «для остальной страны» — из первой карточки предупреждения.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

from threatmap.adapters.common import EXCERPT_MAX_LEN, merge_by_country
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import at_level, normalize_at
from threatmap.core.reasons import reason_tags
from threatmap.core.text import html_blocks, sentences, text_hash, truncate

BASE = "https://www.bmeia.gv.at"
LIST_URL = BASE + "/reise-services/laender-a-bis-z"
COUNTRY_URL = BASE + "/reise-services/reiseinformation/land/{slug}"

_LIST_RE = re.compile(
    r'<a href="/reise-services/reiseinformation/land/([a-z0-9-]+)"><img class="rounded-circle'
    r'[^"]*" alt="[^"]*" src="/typo3temp/assets/_processed_/\w/\w/csm_([a-z]{2})_'
)
# Страны без флага в списке и флаги, которые не совпадают со страной
# (у Виргинских островов США — флаг США)
EXTRA = {"taiwan-chinesisches-taipei": "TW", "us-virgin-islands": "VI"}
_SIDEBAR_RE = re.compile(
    r"Sicherheitsstufe(?:&nbsp;|\s)+(\d)\s*(\(regional\))?\s*</a>\s*(?:seit(?:&nbsp;|\s)+([\d.]+))?"
)
_PARA_RE = re.compile(r"<p>(.*?)</p>", re.S)
_STUFE_RE = re.compile(r"Sicherheitsstufe(?:&nbsp;|\s)+(\d)")
_REST_RE = re.compile(r"Rest des Landes|übrigen Landes|restlichen Land", re.I)


def parse_index(page: str) -> dict[str, str]:
    """{slug: ISO2}; пустой список — сбой источника."""
    found = {slug: iso.upper() for slug, iso in _LIST_RE.findall(page)}
    if not found:
        raise ValueError("AT: в списке стран нет записей")
    return {**found, **{s: c for s, c in EXTRA.items() if s in page}}


CountryInfo = tuple[
    int | None, bool, int | None, str, datetime | None, list[tuple[int | None, str]]
]


def parse_country(page: str) -> CountryInfo:
    """(ступень, только регионы, ступень остальной страны, выдержка, «seit», фразы по районам)."""
    side = _SIDEBAR_RE.search(page)
    if side is None:
        return None, False, None, "", None, []
    stufe, regional = int(side.group(1)), bool(side.group(2))
    since = None
    if side.group(3):
        try:
            since = datetime.strptime(side.group(3), "%d.%m.%Y").replace(tzinfo=UTC)
        except ValueError:
            since = None
    # Абзацы с упоминанием ступени: у одних стран они в цветной карточке сверху,
    # у других (Франция) — внутри раздела «Sicherheit»; ссылка в боковой колонке — не абзац
    paras = [p for p in _PARA_RE.findall(page) if _STUFE_RE.search(p)]
    rest = None
    for para in paras:
        if _REST_RE.search(para) and (m := _STUFE_RE.search(para)):
            rest = int(m.group(1))
            break
    blocks = html_blocks(paras[0]) if paras else []
    lead = " ".join(sentences(" ".join(blocks))[:2]) if blocks else ""
    # Каждый абзац со ступенью — отдельная фраза о районе: «Sicherheitsstufe 3 … gilt für …»
    # Один абзац на ступень: та же ступень повторяется в карточке сверху и в разделе ниже
    notes: list[tuple[int | None, str]] = []
    used: set[int | None] = set()
    for para in paras:
        if (m := _STUFE_RE.search(para)) and (lvl := at_level(int(m.group(1)))) not in used:
            used.add(lvl)
            notes.append((lvl, " ".join(html_blocks(para))))
    excerpt = truncate(lead, EXCERPT_MAX_LEN) if lead else ""
    return stufe, regional, rest, excerpt, since, notes


def parse(
    index: dict[str, str], *, pages: dict[str, str | None], fetched_at: datetime
) -> ParseResult:
    advisories: list[Advisory] = []
    errors: list[str] = []
    for slug, code in sorted(index.items()):
        page = pages.get(slug)
        if page is None:
            errors.append(f"AT: страница {slug} не загрузилась")
            continue
        stufe, regional, rest, excerpt, since, notes = parse_country(page)
        reading = normalize_at(stufe, regional=regional, rest=rest)
        if reading.level is None:
            errors.append(f"AT: ступень не найдена у {slug}")
        raw_level = f"Sicherheitsstufe {stufe}" + (" (regional)" if regional else "")
        text = f"{raw_level}\n{excerpt}"
        advisories.append(
            Advisory(
                source="at",
                country=code,
                raw_level=raw_level if stufe else "—",
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=COUNTRY_URL.format(slug=slug),
                published_at=since,
                fetched_at=fetched_at,
                excerpt=excerpt,
                reason_tags=reason_tags(excerpt),
                regions=regions.collect(notes, whole=reading.level),
            )
        )
    # Несколько страниц на одну страну (материк и заморские части) — сливаем
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
