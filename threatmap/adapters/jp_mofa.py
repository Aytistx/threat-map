"""Япония, МИД: открытые данные 海外安全情報 (XML, бесплатно, коммерческое использование разрешено).

Файл страны country/<код>L.xml: в шапке флаги riskLevel1..4 (какие 危険レベル
действуют где-то в стране) и вводный абзац riskLead последнего 危険情報. Дальше
в файле — письма консульства, они для уровня не нужны. Коды стран — внутренние
(country.xlsx), сопоставлены с ISO вручную (jp_code_to_iso2 в config).
Проверено 08.12.2026: срок хранения в год касается писем консульства, а не шапки —
危険情報 в шапке держится годами (самый старый — 2021 год), пустая шапка = 危険情報 нет.
Исключение — страны вне шкалы 危険レベル (jp_outside_scale в config): у Северной Кореи
шапка пустая, но правительство отдельно просит не ездить туда с любой целью (渡航自粛).
Уровень 0 читался бы как «обычные меры», поэтому такие страны не попадают в данные JP —
в карточке «не публикует оценку».
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import datetime, timedelta, timezone

from threatmap.adapters.common import EXCERPT_MAX_LEN, merge_by_country
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_jp
from threatmap.core.text import collapse_ws, text_hash, truncate

COUNTRY_URL = "https://www.ezairyu.mofa.go.jp/opendata/country/{code}L.xml"
HAZARD_URL = "https://www.anzen.mofa.go.jp/info/pchazardspecificinfo_{key}.html"
TOP_URL = "https://www.anzen.mofa.go.jp/"
JST = timezone(timedelta(hours=9))

_FLAG_RE = re.compile(r"<riskLevel([1-4])>\s*1\s*</riskLevel\1>")
_LEAD_RE = re.compile(r"<riskLead>(.*?)</riskLead>", re.S)
_LEAVE_RE = re.compile(r'<riskLeaveDate keyCd="([^"]+)">([^<]+)</riskLeaveDate>')
_FW = str.maketrans("１２３４", "1234")
# «ウクライナ全土に対して…危険レベル４» — уровень на всю страну
_NATIONWIDE_RE = re.compile(r"全土[^。]{0,40}?レベル\s*([1-4１-４])")


def parse_country(xml: str) -> tuple[list[int], int | None, str, str | None, datetime | None]:
    """(флаги уровней, уровень «全土», вводный абзац, ключ 危険情報, дата публикации)."""
    head = xml.split("<mail>", 1)[0]
    if "<opendata" not in head:
        raise ValueError("JP: не файл открытых данных")
    flags = sorted({int(f) for f in _FLAG_RE.findall(head)})
    lead_match = _LEAD_RE.search(head)
    lead = collapse_ws(lead_match.group(1)) if lead_match else ""
    nation = _NATIONWIDE_RE.search(lead)
    nationwide = int(nation.group(1).translate(_FW)) if nation else None
    leave = _LEAVE_RE.search(head)
    key, published = (leave.group(1), leave.group(2)) if leave else (None, None)
    when = None
    if published:
        try:
            when = datetime.strptime(published.strip(), "%Y/%m/%d %H:%M:%S").replace(tzinfo=JST)
        except ValueError:
            when = None
    return flags, nationwide, lead, key, when


def _lead_excerpt(lead: str) -> str:
    # Первое предложение (до «。»), без маркера «●»
    first = lead.lstrip("●・ ").split("。", 1)[0]
    return truncate(first + "。", EXCERPT_MAX_LEN) if first else ""


def parse(
    files: Mapping[str, str | None],
    *,
    code_to_iso2: Mapping[str, str],
    fetched_at: datetime,
    outside_scale: Collection[str] = (),
) -> ParseResult:
    advisories: list[Advisory] = []
    errors: list[str] = []
    for code, xml in sorted(files.items()):
        iso2 = code_to_iso2.get(code)
        if iso2 is None:
            errors.append(f"JP: код {code} не сопоставлен с ISO")
            continue
        if iso2 in outside_scale:
            continue
        if xml is None:
            errors.append(f"JP: файл {code} не загрузился")
            continue
        try:
            flags, nationwide, lead, key, when = parse_country(xml)
        except ValueError as exc:
            errors.append(f"JP {code}: {exc}")
            continue
        reading = normalize_jp(flags, nationwide=nationwide)
        raw = "危険レベル " + "/".join(str(f) for f in reversed(flags)) if flags else "—"
        excerpt = _lead_excerpt(lead)
        advisories.append(
            Advisory(
                source="jp",
                country=iso2,
                raw_level=raw,
                reading=reading,
                text=f"{raw}\n{lead}",
                text_hash=text_hash(f"{raw}\n{lead}"),
                url=HAZARD_URL.format(key=key) if key else TOP_URL,
                published_at=when,
                fetched_at=fetched_at,
                excerpt=excerpt,
                regions=regions.collect(regions.japanese_sentences(lead), whole=reading.level),
            )
        )
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
