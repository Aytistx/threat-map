"""Тексты уведомлений подписчикам (чисто, без I/O).

Фразы — те же ключи chg_* из i18n.js, что в ленте на карте и в RSS (feeds.describe),
чтобы бот, карта и лента говорили одинаково. Разметка — HTML-режим Telegram.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

from threatmap.core.notify import Change
from threatmap.core.text import truncate
from threatmap.feeds import describe

MAX_COUNTRIES = 5  # сообщений одному человеку за запуск; остальное — одной строкой
MAX_LINES = 6  # изменений в сообщении о стране
QUOTE_LEN = 200
# У смены уровня evidence — сырой уровень МИДа («Level 4: Do Not Travel»), фраза его уже передаёт
_NO_QUOTE = frozenset({"level_up", "level_down", "consensus_up", "airspace"})


@dataclass(frozen=True, slots=True)
class Message:
    chat_id: int
    text: str
    reply_markup: Mapping[str, Any] = field(default_factory=dict)


def flag(iso: str) -> str:
    if len(iso) != 2 or not iso.isascii() or not iso.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso.upper())


def map_url(site_url: str, iso: str) -> str:
    return f"{site_url}#country={iso}"


def _quote(change: Change, lang: str) -> str:
    if change.get("kind") in _NO_QUOTE or not change.get("evidence"):
        return ""
    tr = change.get("evidence_tr") or {}
    text = tr.get(lang) if isinstance(tr, Mapping) else None
    return truncate(str(text or change["evidence"]), QUOTE_LEN)


def country_message(
    chat_id: int,
    iso: str,
    name: str,
    changes: Sequence[Change],
    *,
    strings: Mapping[str, str],
    lang: str,
    site_url: str,
) -> Message:
    lines = [f"<b>{flag(iso)} {escape(name)}</b>".replace("<b> ", "<b>")]
    for change in changes[:MAX_LINES]:
        lines.append("• " + escape(describe(change, strings)))
        quote = _quote(change, lang)
        if quote:
            lines.append(f"  <i>«{escape(quote)}»</i>")
    if len(changes) > MAX_LINES:
        lines.append("• …")
    lines.append("")
    lines.append(f"<i>{escape(strings.get('signal_note', ''))}</i>")
    buttons: list[list[dict[str, Any]]] = [
        [
            {
                "text": strings.get("ntf_open", "Open on the map"),
                "web_app": {"url": map_url(site_url, iso)},
            }
        ]
    ]
    source = next((c.get("url") for c in changes if c.get("url")), None)
    if source:
        buttons.append([{"text": strings.get("open_source", "Official page"), "url": str(source)}])
    return Message(chat_id, "\n".join(lines), {"inline_keyboard": buttons})


def build(
    selected: Mapping[int, Mapping[str, Sequence[Change]]],
    *,
    names: Mapping[int, Mapping[str, str]],
    langs: Mapping[int, str],
    strings: Mapping[str, Mapping[str, str]],
    site_url: str,
) -> list[Message]:
    """Сообщения всем получателям: по одному на страну, не больше MAX_COUNTRIES на человека."""
    out: list[Message] = []
    for chat_id, per_country in selected.items():
        lang = langs.get(chat_id, "en")
        tr = strings.get(lang) or strings["en"]
        countries = list(per_country.items())
        for iso, changes in countries[:MAX_COUNTRIES]:
            name = names.get(chat_id, {}).get(iso) or iso
            out.append(
                country_message(
                    chat_id, iso, name, changes, strings=tr, lang=lang, site_url=site_url
                )
            )
        rest = len(countries) - MAX_COUNTRIES
        if rest > 0:
            text = tr.get("ntf_more", "…and {n} more countries changed.").replace("{n}", str(rest))
            out.append(
                Message(
                    chat_id,
                    escape(text),
                    {
                        "inline_keyboard": [
                            [
                                {
                                    "text": tr.get("ntf_open", "Open on the map"),
                                    "web_app": {"url": site_url},
                                }
                            ]
                        ]
                    },
                )
            )
    return out
