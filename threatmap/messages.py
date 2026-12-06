"""Тексты уведомлений подписчикам (чисто, без I/O).

Фразы — те же ключи chg_* из i18n.js, что в ленте на карте и в RSS (feeds.describe),
чтобы бот, карта и лента говорили одинаково. Разметка — HTML-режим Telegram.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from html import escape
from typing import Any

from threatmap.core.notify import NOT_MENTIONED, Change, PlaceHit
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


def level_label(strings: Mapping[str, str], level: Any) -> str:
    if level is None or level == NOT_MENTIONED:
        return strings.get("level_none", "?")
    return strings.get(f"level_{level}", str(level))


def _line(change: Change, strings: Mapping[str, str]) -> str:
    if change.get("kind") == "disaster":
        # Для бедствий своя фраза: тип и уровень тревоги GDACS, а не «МИД сменил уровень»
        return (
            strings.get("ntf_disaster", "Natural disaster")
            .replace(
                "{type}",
                strings.get(f"gdacs_type_{change.get('type')}", str(change.get("type") or "")),
            )
            .replace(
                "{alert}",
                strings.get(f"gdacs_alert_{change.get('alert')}", str(change.get("alert") or "")),
            )
        )
    return describe(change, strings)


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
    plus: bool = False,
) -> Message:
    lines = [f"<b>{flag(iso)} {escape(name)}</b>".replace("<b> ", "<b>")]
    for change in changes[:MAX_LINES]:
        lines.append("• " + escape(_line(change, strings)))
        previous = str(change.get("previous") or "")
        if plus and change.get("kind") == "wording_changed" and previous:
            # «Было / стало» — функция Plus; прежний текст хранится только с 05.12
            before = escape(truncate(previous, QUOTE_LEN))
            after = escape(_quote(change, lang))
            lines.append(f"  {escape(strings.get('ntf_before', 'Before'))}: <i>«{before}»</i>")
            lines.append(f"  {escape(strings.get('ntf_after', 'Now'))}: <i>«{after}»</i>")
            continue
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
    plus: frozenset[int] = frozenset(),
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
                    chat_id,
                    iso,
                    name,
                    changes,
                    strings=tr,
                    lang=lang,
                    site_url=site_url,
                    plus=chat_id in plus,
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


def _map_button(strings: Mapping[str, str], url: str) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": strings.get("ntf_open", "Open on the map"), "web_app": {"url": url}}]
        ]
    }


def place_message(
    chat_id: int,
    *,
    country: str,
    name: str,
    place: str,
    level: int,
    hits: Sequence[PlaceHit],
    strings: Mapping[str, str],
    site_url: str,
) -> Message:
    """Уровень района изменился. Только по фразам МИДов — эвристика, так и пишем."""
    lines = [f"<b>{flag(country)} {escape(name)} · {escape(place)}</b>".replace("<b> ", "<b>")]
    if level == NOT_MENTIONED:
        lines.append("• " + escape(strings.get("ntf_place_gone", "")))
    else:
        lines.append(
            "• "
            + escape(
                strings.get("ntf_place_now", "").replace("{level}", level_label(strings, level))
            )
        )
        for hit in hits[:3]:
            src = strings.get(f"src_{hit.src}", hit.src)
            lines.append(f"  {escape(src)}: <i>«{escape(truncate(hit.text, QUOTE_LEN))}»</i>")
    lines += ["", f"<i>{escape(strings.get('ntf_place_note', ''))}</i>"]
    return Message(chat_id, "\n".join(lines), _map_button(strings, map_url(site_url, country)))


def _country_line(
    iso: str, name: str, summary: Mapping[str, Any], strings: Mapping[str, str]
) -> str:
    entry = summary.get(iso) if isinstance(summary.get(iso), Mapping) else {}
    consensus = entry.get("consensus") if isinstance(entry, Mapping) else None
    strictest = entry.get("max") if isinstance(entry, Mapping) else None
    line = f"{flag(iso)} <b>{escape(name)}</b> — {escape(level_label(strings, consensus))}".lstrip()
    if strictest is not None and strictest != consensus:
        line += " · " + escape(
            strings.get("ntf_strictest", "").replace("{level}", level_label(strings, strictest))
        )
    return line


def trip_message(
    chat_id: int,
    *,
    countries: Mapping[str, str],
    start: str,
    end: str,
    summary: Mapping[str, Any],
    strings: Mapping[str, str],
    site_url: str,
) -> Message:
    """Сводка за 3 дня до вылета: текущий уровень по каждой стране маршрута."""
    title = strings.get("ntf_trip_title", "").replace("{start}", start).replace("{end}", end)
    lines = [f"<b>✈️ {escape(title)}</b>", ""]
    lines += [_country_line(iso, name, summary, strings) for iso, name in countries.items()]
    lines += [
        "",
        escape(strings.get("ntf_trip_note", "")),
        f"<i>{escape(strings.get('ntf_heuristic', ''))}</i>",
    ]
    first = next(iter(countries), "")
    return Message(
        chat_id,
        "\n".join(lines).rstrip(),
        _map_button(strings, map_url(site_url, first) if first else site_url),
    )


def weekly_message(
    chat_id: int,
    *,
    countries: Mapping[str, str],
    changes: Sequence[Change],
    summary: Mapping[str, Any],
    strings: Mapping[str, str],
    site_url: str,
) -> Message:
    """Личная недельная сводка: уровень и изменения за 7 дней по каждой стране подписки."""
    lines = [f"<b>🗓 {escape(strings.get('ntf_weekly_title', ''))}</b>"]
    for iso, name in countries.items():
        lines += ["", _country_line(iso, name, summary, strings)]
        mine = [c for c in changes if c.get("country") == iso]
        if not mine:
            lines.append("  " + escape(strings.get("ntf_weekly_quiet", "")))
        for change in mine[:3]:
            lines.append("  • " + escape(_line(change, strings)))
        if len(mine) > 3:
            lines.append(
                "  " + escape(strings.get("ntf_weekly_more", "").replace("{n}", str(len(mine) - 3)))
            )
    return Message(chat_id, "\n".join(lines), _map_button(strings, site_url))


def to_groups(msgs: Sequence[Message], groups: Mapping[int, Sequence[int]]) -> list[Message]:
    """Копии сообщений в группы владельца.

    web_app-кнопки в группах не работают — вместо них обычная ссылка на карту.
    """
    out: list[Message] = []
    for msg in msgs:
        for group_id in groups.get(msg.chat_id, ()):
            rows = []
            for row in msg.reply_markup.get("inline_keyboard", []):
                new_row = []
                for b in row:
                    if "web_app" in b:
                        new_row.append({"text": b["text"], "url": b["web_app"]["url"]})
                    else:
                        new_row.append(b)
                rows.append(new_row)
            out.append(Message(group_id, msg.text, {"inline_keyboard": rows}))
    return out
