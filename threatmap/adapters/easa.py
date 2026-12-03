"""EASA: бюллетени CZIB по воздушному пространству зон конфликтов.

Это не уровень опасности для путешественника, а предупреждение авиакомпаниям,
поэтому в сводный балл EASA не входит: в карточке отдельный блок, а появление
нового активного бюллетеня — сигнал «авиация».
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from threatmap.adapters.common import merge_by_country
from threatmap.core.models import Advisory, LevelReading, ParseResult
from threatmap.core.text import collapse_ws, text_hash

URL = "https://www.easa.europa.eu/en/domains/air-operations/czibs/export-json?page&_format=json"
NODE_URL = "https://www.easa.europa.eu/en/node/{nid}"

_NID_RE = re.compile(r"^\d+$")


def _issued(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        # Формат EASA: 2026-07-08T00:00:00+0300 — без двоеточия в смещении
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None


def parse(raw: Any, *, name_to_iso2: Mapping[str, str], fetched_at: datetime) -> ParseResult:
    zones = raw.get("conflict_zones") if isinstance(raw, dict) else None
    if not isinstance(zones, list) or not zones:
        raise ValueError("EASA: нет conflict_zones")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for zone in zones:
        if not isinstance(zone, dict) or zone.get("status") != "Active":
            continue
        name = collapse_ws(html.unescape(str(zone.get("name", ""))))
        nid = str(zone.get("Nid", ""))
        countries = [
            collapse_ws(html.unescape(c))
            for c in str(zone.get("country", "")).split(",")
            if c.strip()
        ]
        if not countries:
            errors.append(f"EASA: у активного бюллетеня нет стран: {name}")
            continue
        for country_name in countries:
            iso = name_to_iso2.get(country_name)
            if iso is None:
                errors.append(f"EASA: страна не сопоставлена с ISO: {country_name!r}")
                continue
            advisories.append(
                Advisory(
                    source="easa",
                    country=iso,
                    raw_level=name,
                    reading=LevelReading(level=None),
                    text=name,
                    text_hash=text_hash(name),
                    url=NODE_URL.format(nid=nid) if _NID_RE.match(nid) else URL,
                    published_at=_issued(zone.get("issued_date")),
                    fetched_at=fetched_at,
                    excerpt=name,
                )
            )
    return ParseResult(advisories=tuple(merge_by_country(advisories)), errors=tuple(errors))
