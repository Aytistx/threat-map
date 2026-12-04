"""GDACS (ООН + Еврокомиссия): оповещения о стихийных бедствиях, RSS.

Отдельный слой: не оценка МИДов и в сводный балл не входит. Уровни GDACS —
Green/Orange/Red (ожидаемое гуманитарное воздействие), лицензия CC BY 4.0
(указана в самом фиде). Показываем текущие события и закончившиеся недавно.

У события на несколько стран фид даёт один ISO3 (первой страны), остальные —
только английскими названиями; их сопоставляем по таблице gdacs_name_to_iso2.
Несопоставленные названия (часто это не страны: «Aleutian Islands») пропускаем.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

URL = "https://www.gdacs.org/xml/rss.xml"
LICENSE = "CC BY 4.0"
# Недавно закончившиеся события ещё полезно видеть: последствия длятся дольше
RECENT_DAYS = 7

_NS = {"gdacs": "http://www.gdacs.org", "geo": "http://www.w3.org/2003/01/geo/wgs84_pos#"}
EVENT_TYPES = ("EQ", "TC", "FL", "VO", "DR", "WF", "TS")
ALERT_LEVELS = ("Green", "Orange", "Red")


@dataclass(frozen=True)
class Event:
    id: str
    type: str
    alert: str
    country: str | None  # страна из ISO3 фида
    countries: list[str]  # все затронутые страны, которые удалось сопоставить
    countries_text: str
    title: str
    lat: float
    lon: float
    start: str | None
    end: str | None
    current: bool
    url: str


def _text(item: ET.Element, path: str) -> str:
    node = item.find(path, _NS)
    return (node.text or "").strip() if node is not None else ""


def _date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None


def parse(
    xml_text: str,
    *,
    iso3_to_iso2: Mapping[str, str],
    now: datetime,
    name_to_iso2: Mapping[str, str] | None = None,
) -> tuple[list[Event], list[str]]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"GDACS: битый XML: {exc}") from exc
    items = root.findall("./channel/item")
    if not items:
        raise ValueError("GDACS: в фиде нет событий")
    events: list[Event] = []
    errors: list[str] = []
    since = now - timedelta(days=RECENT_DAYS)
    for item in items:
        guid = _text(item, "guid")
        etype = _text(item, "gdacs:eventtype")
        alert = _text(item, "gdacs:alertlevel")
        if etype not in EVENT_TYPES or alert not in ALERT_LEVELS:
            errors.append(f"GDACS {guid}: тип/уровень не распознан: {etype!r} {alert!r}")
            continue
        current = _text(item, "gdacs:iscurrent").lower() == "true"
        end = _date(_text(item, "gdacs:todate"))
        if not current and (end is None or end < since):
            continue
        try:
            lat = float(_text(item, "geo:Point/geo:lat"))
            lon = float(_text(item, "geo:Point/geo:long"))
        except ValueError:
            errors.append(f"GDACS {guid}: нет координат")
            continue
        start = _date(_text(item, "gdacs:fromdate"))
        link = _text(item, "link").replace("http://", "https://", 1)
        iso3 = _text(item, "gdacs:iso3").upper()
        names = [p.strip() for p in _text(item, "gdacs:country").split(",") if p.strip()]
        primary = iso3_to_iso2.get(iso3)
        codes = [primary] if primary else []
        for name in names:
            code = (name_to_iso2 or {}).get(name)
            if code and code not in codes:
                codes.append(code)
        events.append(
            Event(
                id=guid,
                type=etype,
                alert=alert,
                country=primary,
                countries=codes,
                countries_text=", ".join(names),
                title=_text(item, "title"),
                lat=lat,
                lon=lon,
                start=start.isoformat() if start else None,
                end=end.isoformat() if end else None,
                current=current,
                url=link if link.startswith("https://") else "https://www.gdacs.org/",
            )
        )
    # Сначала самые серьёзные: Red, затем Orange, затем Green
    events.sort(key=lambda e: (-ALERT_LEVELS.index(e.alert), e.end or ""), reverse=False)
    return events, errors


def to_doc(events: list[Event], *, built_at: datetime) -> dict[str, Any]:
    return {
        "built_at": built_at.isoformat(),
        "license": LICENSE,
        "page": "https://www.gdacs.org/",
        "events": [asdict(e) for e in events],
    }
