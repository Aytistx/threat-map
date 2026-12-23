"""Auswärtiges Amt: GET /opendata/travelwarning (список с флагами) + /travelwarning/{id} (детали).

Флаги дают уровень; из деталей берём начало раздела безопасности как выдержку
и ссылку на публичную страницу страны. Теги причин из немецкого текста не ставим:
типовые разделы про Kriminalität/Terrorismus есть у всех стран, это шум.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from threatmap.adapters.common import EXCERPT_MAX_LEN
from threatmap.core import regions
from threatmap.core.models import Advisory, ParseResult
from threatmap.core.normalize import normalize_de
from threatmap.core.text import html_blocks, html_to_text, text_hash, truncate

LIST_URL = "https://www.auswaertiges-amt.de/opendata/travelwarning"
DETAIL_URL = "https://www.auswaertiges-amt.de/opendata/travelwarning/{id}"

_COUNTRY_PAGE_RE = re.compile(
    r"https://www\.auswaertiges-amt\.de/de/service/laender/[a-z0-9-]+-node[^\"'\s<>]*"
)
_SECTION_START_RE = re.compile(
    r"^(?:Aktuelles|Sicherheit(?:\s*[-–]\s*(?:Teil)?reisewarnung)?)$", re.I
)
# Эвристика: отговаривают от поездок в часть страны, даже если флаг не выставлен
_PARTIAL_ADVICE_RE = re.compile(
    r"(?:Regionen|Gebiete|Teile|Provinz|Bundesstaat|Grenzgebiet)[^.]{0,200}?wird\s+"
    r"(?:dringend\s+)?abgeraten|wird\s+(?:dringend\s+)?abgeraten[^.]{0,40}?(?:Regionen|Gebiete)",
    re.IGNORECASE,
)
# «Von (nicht notwendigen) Reisen nach Kuba / in die Vereinigten Arabischen Emirate wird
# (derzeit) (dringend) abgeraten» — куда именно отговаривают ехать
_TRAVEL_ADVICE_RE = re.compile(
    r"Von\s+(?:nicht\s+(?:unbedingt\s+)?(?:notwendigen|erforderlichen)\s+)?"
    r"(?:Einzel|Individual)?[Rr]eisen\s+(?:nach|in\s+(?:die|den|das))\s+"
    r"([^.;:]{2,120}?)\s+wird\s+(?:derzeit\s+|weiterhin\s+)*(?:dringend\s+)?abgeraten"
)
# Запасные названия стран, по которым AA отговаривает от поездок целиком. API иногда на один
# сбор меняет countryName (22.12.2026: ОАЭ и КНДР при том же тексте на час «упали» 2 → 0 и
# вернулись), а от совпадения названия зависит уровень всей страны
_NAME_FALLBACK: Mapping[str, tuple[str, ...]] = {
    "AE": ("Vereinigte Arabische Emirate",),
    "BH": ("Bahrain",),
    "CU": ("Kuba",),
    "KP": ("Demokratische Volksrepublik Korea",),
    "KW": ("Kuwait",),
    "QA": ("Katar",),
}
SECTION_SCAN_CHARS = 2000
_FLAGS = ("warning", "partialWarning", "situationWarning", "situationPartWarning")


def _raw_level(entry: Mapping[str, Any]) -> str:
    names = {
        "warning": "Reisewarnung",
        "partialWarning": "Teilreisewarnung",
        "situationWarning": "Von Reisen wird abgeraten",
        "situationPartWarning": "Von Reisen in Teile wird abgeraten",
    }
    active = [names[f] for f in _FLAGS if entry.get(f) is True]
    return ", ".join(active) if active else "Keine Reisewarnung"


def _same_name(target: str, country_name: str) -> bool:
    """«Vereinigten Arabischen Emirate» ~ «Vereinigte Arabische Emirate»: те же слова до окончаний.

    Немецкие падежи меняют только хвост слова, поэтому сравниваем слова без последних букв.
    Пояснение в скобках у названия («… Korea (Nordkorea)») не учитывается.
    """
    name = re.sub(r"\s*\(.*?\)", "", country_name).split()
    words = target.split()
    if not name or len(words) != len(name):
        return False
    for a, b in zip(words, name, strict=True):
        n = max(min(len(a), len(b)) - 2, 3)
        if a[:n].lower() != b[:n].lower():
            return False
    return True


def travel_advice(section: str, *country_names: str) -> tuple[bool, bool]:
    """(отговаривают от поездок во всю страну, отговаривают от поездок в её часть) — ЭВРИСТИКА."""
    whole = part = False
    for target in _TRAVEL_ADVICE_RE.findall(section[:SECTION_SCAN_CHARS]):
        if any(_same_name(target.strip(), name) for name in country_names):
            whole = True
        else:
            part = True
    return whole, part


def security_section(blocks: list[str]) -> str:
    """Текст от первого заголовка «Aktuelles»/«Sicherheit…» — до него идёт типовой баннер."""
    for i, block in enumerate(blocks):
        if _SECTION_START_RE.match(block):
            rest = blocks[i + 1 :]
            # Пункты списков без знаков препинания иначе слипаются в одну фразу
            return " ".join(
                b if j == len(rest) - 1 or b[-1] in ".:!?;," else b + ";"
                for j, b in enumerate(rest)
            )
    return ""


def _epoch(value: Any) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def _detail_body(detail: Any, content_id: str) -> Mapping[str, Any] | None:
    if not isinstance(detail, dict):
        return None
    response = detail.get("response")
    if not isinstance(response, dict):
        return None
    body = response.get(content_id)
    return body if isinstance(body, dict) else None


def parse(raw: Any, *, details: Mapping[str, Any], fetched_at: datetime) -> ParseResult:
    """details: ответы /travelwarning/{id} по id; отсутствующие — не ошибка, а нет выдержки."""
    response = raw.get("response") if isinstance(raw, dict) else None
    ids = response.get("contentList") if isinstance(response, dict) else None
    # При сбое API отдаёт пустой JSON — это не «всё спокойно»
    if not isinstance(response, dict) or not isinstance(ids, list) or not ids:
        raise ValueError("DE: в ответе нет response.contentList")
    advisories: list[Advisory] = []
    errors: list[str] = []
    for content_id in ids:
        entry = response.get(str(content_id))
        if not isinstance(entry, dict):
            errors.append(f"DE: нет записи для id {content_id}")
            continue
        country = str(entry.get("countryCode", "")).upper()
        if not re.fullmatch(r"[A-Z]{2}", country):
            errors.append(f"DE: некорректный countryCode у id {content_id}")
            continue
        if not all(isinstance(entry.get(f), bool) for f in _FLAGS):
            errors.append(f"DE: флаги не bool у {country}")
            continue
        body = _detail_body(details.get(str(content_id)), str(content_id))
        content = str(body.get("content", "")) if body else ""
        section = security_section(html_blocks(content))
        whole_advice, part_advice = travel_advice(
            section, str(entry.get("countryName", "")), *_NAME_FALLBACK.get(country, ())
        )
        text_advice = part_advice or bool(_PARTIAL_ADVICE_RE.search(section[:SECTION_SCAN_CHARS]))
        reading = normalize_de(
            warning=entry["warning"],
            partial_warning=entry["partialWarning"],
            situation_warning=entry["situationWarning"],
            situation_part_warning=entry["situationPartWarning"],
            text_partial_advice=text_advice,
            text_whole_advice=whole_advice,
        )
        raw_level = _raw_level(entry)
        if not entry["warning"] and not entry["situationWarning"] and whole_advice:
            raw_level += " (im Text: von Reisen wird abgeraten)"
        elif text_advice and not any(entry[f] for f in _FLAGS):
            raw_level += " (im Text: Teilgebiete abgeraten)"
        page = _COUNTRY_PAGE_RE.search(content)
        text = html_to_text(content)
        advisories.append(
            Advisory(
                source="de",
                country=country,
                raw_level=raw_level,
                reading=reading,
                text=text,
                text_hash=text_hash(text),
                url=page.group(0) if page else DETAIL_URL.format(id=content_id),
                published_at=_epoch(entry.get("lastModified")),
                fetched_at=fetched_at,
                excerpt=truncate(section, EXCERPT_MAX_LEN) if section else "",
                regions=regions.collect(regions.german_sentences(text), whole=reading.level),
            )
        )
    return ParseResult(advisories=tuple(advisories), errors=tuple(errors))
