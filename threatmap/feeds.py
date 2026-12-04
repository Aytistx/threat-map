"""RSS-ленты изменений: общая и по стране.

Чистые функции: на вход — публичные записи ленты (как в changes.json) и английские
строки интерфейса из i18n.js, на выход — текст XML. Файлы пишет run.py.
RSS, а не Atom: его понимают все читалки, включая встроенные в Telegram-боты.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from email.utils import format_datetime
from typing import Any
from xml.sax.saxutils import escape

COUNTRY_FEED_LIMIT = 50
# Первый вариант в таблице двусмысленный («Korea», «Congo») — уточняем вручную
_NAME_OVERRIDES = {"KR": "South Korea", "CG": "Republic of the Congo", "VA": "Vatican City"}


def country_names(en_name_to_iso2: Mapping[str, str]) -> dict[str, str]:
    """ISO → английское название. В таблице на код бывает несколько вариантов
    названия; берём первый — база таблицы идёт раньше ручных дополнений."""
    out: dict[str, str] = {}
    for name, code in en_name_to_iso2.items():
        out.setdefault(code, name.strip())
    return {**out, **_NAME_OVERRIDES}


def _fill(template: str, values: Mapping[str, str]) -> str:
    for k, v in values.items():
        template = template.replace("{" + k + "}", v)
    return template


def describe(change: Mapping[str, Any], strings: Mapping[str, str]) -> str:
    """Та же фраза, что в ленте на карте (ключи chg_* из i18n.js)."""

    def level(v: Any) -> str:
        return "?" if v is None else strings.get(f"level_{v}", str(v))

    src = change.get("src")
    return _fill(
        strings.get(f"chg_{change['kind']}", str(change["kind"])),
        {
            "src": strings.get(f"src_{src}", str(src or "")),
            "before": level(change.get("before")),
            "after": level(change.get("after")),
        },
    )


def _guid(change: Mapping[str, Any]) -> str:
    # Устойчивый id записи: читалка не должна показывать её дважды после пересборки
    raw = "|".join(str(change.get(k) or "") for k in ("kind", "country", "src", "at"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _item(
    change: Mapping[str, Any],
    *,
    strings: Mapping[str, str],
    names: Mapping[str, str],
    site_url: str,
) -> str:
    code = str(change["country"])
    name = names.get(code, code)
    title = f"{name}: {describe(change, strings)}"
    parts: list[str] = []
    if change.get("previous"):
        parts.append(f"Before: «{change['previous']}»")
        parts.append(f"Now: «{change.get('evidence', '')}»")
    elif change.get("evidence") and change["kind"] not in ("level_up", "level_down"):
        parts.append(f"«{change['evidence']}»")
    elif change.get("evidence"):
        parts.append(f"{strings.get('source_level', 'Their level')}: {change['evidence']}")
    if change.get("url"):
        parts.append(f"{strings.get('open_source', 'Source')}: {change['url']}")
    parts.append(strings.get("signal_note", ""))
    published = datetime.fromisoformat(str(change["at"]))
    link = f"{site_url}#country={code}"
    return (
        "<item>"
        f"<title>{escape(title)}</title>"
        f"<link>{escape(link)}</link>"
        f'<guid isPermaLink="false">{_guid(change)}</guid>'
        f"<pubDate>{format_datetime(published)}</pubDate>"
        f"<category>{escape(code)}</category>"
        f"<description>{escape(chr(10).join(p for p in parts if p))}</description>"
        "</item>"
    )


def rss(
    changes: Sequence[Mapping[str, Any]],
    *,
    title: str,
    description: str,
    site_url: str,
    self_url: str,
    built_at: datetime,
    strings: Mapping[str, str],
    names: Mapping[str, str],
) -> str:
    items = "".join(_item(c, strings=strings, names=names, site_url=site_url) for c in changes)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        f"<title>{escape(title)}</title>"
        f"<link>{escape(site_url)}</link>"
        f"<description>{escape(description)}</description>"
        "<language>en</language>"
        f'<atom:link href="{escape(self_url)}" rel="self" type="application/rss+xml"/>'
        f"<lastBuildDate>{format_datetime(built_at)}</lastBuildDate>"
        f"{items}</channel></rss>\n"
    )


def by_country(changes: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """Записи по странам, порядок сохраняется (новые сверху), не больше лимита."""
    out: dict[str, list[Mapping[str, Any]]] = {}
    for c in changes:
        items = out.setdefault(str(c["country"]), [])
        if len(items) < COUNTRY_FEED_LIMIT:
            items.append(c)
    return out
