# ruff: noqa: E501 — HTML-шаблоны: разрывать разметку по 100 символов хуже для чтения
"""Статические страницы стран для поисковиков (чисто, без I/O).

Карта — JS-приложение: в её HTML нет текста, и поисковики её не находят. Здесь на каждую
страну и язык собирается обычная HTML-страница с тем же содержимым, что в карточке:
сводный уровень (эвристика), что пишет каждый МИД, районы, изменения, ссылки на источники.
Полных текстов МИДов нет — только уровень, короткая выдержка и ссылка (как на карте).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from html import escape
from typing import Any

from babel import Locale
from babel.dates import format_date

from threatmap.feeds import describe

LANGS = ("en", "es", "ru", "uk")
LANG_NAMES = {"en": "English", "es": "Español", "ru": "Русский", "uk": "Українська"}
BOT_URL = "https://t.me/triporskipbot"
BOT_REF = "seo"
MAX_REGIONS = 4
MAX_CHANGES = 10


def country_names(isos: Iterable[str], lang: str) -> dict[str, str]:
    """Названия по CLDR — тот же источник, что Intl.DisplayNames в карте."""
    territories = Locale.parse(lang).territories
    return {iso: territories.get(iso, iso) for iso in isos}


def slugs(isos: Iterable[str]) -> dict[str, str]:
    """ISO → часть адреса из английского названия: «turkiye», «cote-divoire».

    Один и тот же адрес на всех языках (en/turkiye.html, ru/turkiye.html) — так проще
    связать языковые версии. При совпадении названий добавляется код страны.
    """
    names = country_names(isos, "en")
    out: dict[str, str] = {}
    used: set[str] = set()
    for iso in sorted(names):
        ascii_name = unicodedata.normalize("NFKD", names[iso]).encode("ascii", "ignore").decode()
        slug = re.sub(
            r"[^a-z0-9]+", "-", ascii_name.lower().replace("’", "").replace("'", "")
        ).strip("-")
        slug = slug or iso.lower()
        if slug in used:
            slug = f"{slug}-{iso.lower()}"
        used.add(slug)
        out[iso] = slug
    return out


def _date(value: Any, lang: str) -> str:
    if not value:
        return "—"
    try:
        return format_date(datetime.fromisoformat(str(value)).date(), format="long", locale=lang)
    except (ValueError, TypeError):
        return "—"


def _level(strings: Mapping[str, str], level: Any) -> str:
    return (
        strings.get("level_none", "?")
        if level is None
        else strings.get(f"level_{level}", str(level))
    )


def _fill(template: str, **values: Any) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def _head(
    *,
    lang: str,
    title: str,
    description: str,
    path: str,
    site_url: str,
    alternates: Mapping[str, str],
) -> str:
    links = "".join(
        f'<link rel="alternate" hreflang="{code}" href="{escape(site_url + alt)}">'
        for code, alt in alternates.items()
    )
    links += (
        f'<link rel="alternate" hreflang="x-default" href="{escape(site_url + alternates["en"])}">'
    )
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title>"
        f'<meta name="description" content="{escape(description)}">'
        f'<link rel="canonical" href="{escape(site_url + path)}">{links}'
        '<link rel="stylesheet" href="../pages.css"><link rel="icon" href="../mark.svg">'
        "</head><body>"
    )


def _header(lang: str, alternates: Mapping[str, str], strings: Mapping[str, str]) -> str:
    langs = " · ".join(
        f"<b>{LANG_NAMES[code]}</b>"
        if code == lang
        else f'<a href="../{alt}">{LANG_NAMES[code]}</a>'
        for code, alt in alternates.items()
    )
    return (
        '<header><a class="brand" href="../"><img src="../mark.svg" alt="" width="22" height="22"> '
        f"Trip or Skip</a><nav>{langs}</nav></header><main>"
    )


def _footer(strings: Mapping[str, str], built_at: str, lang: str) -> str:
    return (
        f"</main><footer><p>{escape(strings.get('seo_disclaimer', ''))}</p>"
        f"<p>{escape(_fill(strings.get('seo_updated', ''), date=_date(built_at, lang)))} · "
        f'<a href="index.html">{escape(strings.get("seo_all_countries", ""))}</a></p></footer></body></html>'
    )


def _cta(iso: str, strings: Mapping[str, str]) -> str:
    # Метка _seo в start_param: воркер (REFS в worker/src/logic.js) отмечает ею новых
    # пользователей и подписки — так в статистике бота видно, сколько дали эти страницы
    return (
        '<div class="cta">'
        f'<a class="btn" href="../#country={iso}">{escape(strings.get("seo_open_map", ""))}</a>'
        f'<a class="btn alt" href="{BOT_URL}?startapp={iso}_{BOT_REF}">{escape(strings.get("seo_follow", ""))}</a>'
        "</div>"
    )


def _parts_level(src: Mapping[str, Any]) -> int | None:
    """Уровень районов: официальный (partial_level), иначе строжайшая фраза о районах.

    Фразы о районах — эвристика (core/regions.py), но без них у NL/NZ/AT «Обычные меры»
    при запрете ехать в приграничье читались бы как оценка всей страны.
    """
    partial = src.get("partial_level")
    if isinstance(partial, int):
        return partial
    regions = src.get("regions")
    levels = (
        [r.get("level") for r in regions if isinstance(r, Mapping)]
        if isinstance(regions, list)
        else []
    )
    known = [lvl for lvl in levels if isinstance(lvl, int)]
    return max(known) if known else None


def _regions_only(src: Mapping[str, Any]) -> bool:
    """Строже у МИДа только районы — как в карточке карты (там проверка по partial_level)."""
    level, parts = src.get("level"), _parts_level(src)
    return parts is not None and (level is None or (isinstance(level, int) and parts > level))


def _source_block(src: Mapping[str, Any], strings: Mapping[str, str], lang: str) -> str:
    key = str(src.get("src") or "")
    level, partial = src.get("level"), src.get("partial_level")
    # Цвет полосы — как в карточке карты: при предупреждении только по районам — уровень районов
    shown = _parts_level(src) if _regions_only(src) else level
    parts = [f'<section class="src l{shown}"><h3>{escape(strings.get(f"src_{key}", key))}</h3>']
    state = src.get("state")
    raw = (
        f' <span class="raw">· {escape(strings.get("source_level", ""))}: {escape(str(src["raw"]))}</span>'
        if src.get("raw")
        else ""
    )
    if _regions_only(src):
        # Строже только районы (UK по Турции: страна 0, юго-восток 2): «Обычные меры» без
        # пояснения читаются как оценка всей страны — поэтому крупно районы и явная фраза
        parts.append(
            f'<p class="lvl">▨ {escape(_fill(strings.get("regional_level", ""), level=_level(strings, _parts_level(src))))}{raw}</p>'
            f'<p class="note">{escape(_fill(strings.get("seo_regions_only", ""), level=_level(strings, level)))}</p>'
        )
    elif level is not None:
        parts.append(f'<p class="lvl">{escape(_level(strings, level))}{raw}</p>')
        if partial is not None:
            parts.append(
                f'<p class="note">▨ {escape(_fill(strings.get("regional_level", ""), level=_level(strings, partial)))}</p>'
            )
        elif src.get("has_partial"):
            parts.append(f'<p class="note">▨ {escape(strings.get("partial_unknown", ""))}</p>')
    if state == "no_risks":
        parts.append(f'<p class="note">{escape(strings.get("src_no_risks", ""))}</p>')
    tr = src.get("excerpt_tr") if isinstance(src.get("excerpt_tr"), Mapping) else {}
    excerpt = str((tr or {}).get(lang) or src.get("excerpt") or "")
    if excerpt:
        parts.append(f"<blockquote>{escape(excerpt)}</blockquote>")
    regions = src.get("regions") if isinstance(src.get("regions"), list) else []
    if regions:
        items = []
        for r in regions[:MAX_REGIONS]:
            rtr = r.get("tr") if isinstance(r.get("tr"), Mapping) else {}
            text = str((rtr or {}).get(lang) or r.get("text") or "")
            items.append(
                f"<li><b>{escape(_level(strings, r.get('level')))}</b> — {escape(text)}</li>"
            )
        parts.append(
            f'<p class="sub">{escape(strings.get("regions_title", ""))}</p><ul>{"".join(items)}</ul>'
        )
    meta = f"{escape(strings.get('updated', ''))}: {escape(_date(src.get('updated'), lang))}"
    if src.get("url"):
        meta += f' · <a href="{escape(str(src["url"]))}" rel="nofollow noopener">{escape(strings.get("open_source", ""))}</a>'
    parts.append(f'<p class="meta">{meta}</p></section>')
    return "".join(parts)


def country_page(
    iso: str,
    *,
    lang: str,
    name: str,
    detail: Mapping[str, Any],
    summary: Mapping[str, Any],
    strings: Mapping[str, str],
    site_url: str,
    slug_map: Mapping[str, str],
    built_at: str,
) -> str:
    consensus, strictest = summary.get("consensus"), summary.get("max")
    sources = [s for s in detail.get("sources", []) if isinstance(s, Mapping)]
    title = _fill(strings.get("seo_title", ""), country=name)
    description = _fill(
        strings.get("seo_desc", ""),
        country=name,
        level=_level(strings, consensus),
        n=len(sources),
        date=_date(built_at, lang),
    )
    alternates = {code: f"{code}/{slug_map[iso]}.html" for code in LANGS}
    lead = f'{escape(strings.get("consensus_label", ""))}: <b class="lvl-badge l{consensus}">{escape(_level(strings, consensus))}</b>'
    if strictest is not None and strictest != consensus:
        lead += " · " + escape(
            _fill(strings.get("seo_strictest", ""), level=_level(strings, strictest))
        )
    if any(_regions_only(s) for s in sources):
        lead += f'<br><span class="note">▨ {escape(strings.get("partial_note", ""))}</span>'
    html = [
        _head(
            lang=lang,
            title=title,
            description=description,
            path=alternates[lang],
            site_url=site_url,
            alternates=alternates,
        ),
        _header(lang, alternates, strings),
        f"<h1>{escape(title)}</h1>",
        f'<p class="lead">{lead}</p>',
        f'<p class="note">{escape(strings.get("heuristic_note", ""))}</p>',
        _cta(iso, strings),
        f"<h2>{escape(strings.get('seo_sources', ''))}</h2>",
        "".join(_source_block(s, strings, lang) for s in sources)
        or f'<p class="note">{escape(strings.get("seo_no_data", ""))}</p>',
    ]
    missing = [m for m in detail.get("missing", []) if isinstance(m, Mapping)]
    # Одной строкой на причину: восемь одинаковых пунктов «не публикует оценку» — шум
    for stale, key in ((False, "src_not_covered"), (True, "src_stale")):
        who = [
            strings.get(f"src_short_{m.get('src')}", str(m.get("src")))
            for m in missing
            if (m.get("state") == "stale") == stale
        ]
        if who:
            html.append(
                f'<p class="missing"><b>{escape(", ".join(who))}</b>: {escape(strings.get(key, ""))}</p>'
            )
    changes = [c for c in detail.get("changes", []) if isinstance(c, Mapping)]
    if changes:
        items = "".join(
            f"<li><time>{escape(_date(c.get('at'), lang))}</time> {escape(describe(c, strings))}</li>"
            for c in changes[:MAX_CHANGES]
        )
        html.append(
            f'<h2>{escape(strings.get("seo_changes", ""))}</h2><ul class="changes">{items}</ul>'
        )
    html.append(_cta(iso, strings))
    html.append(_footer(strings, built_at, lang))
    return "".join(html)


def index_page(
    *,
    lang: str,
    summary: Mapping[str, Mapping[str, Any]],
    names: Mapping[str, str],
    strings: Mapping[str, str],
    site_url: str,
    slug_map: Mapping[str, str],
    built_at: str,
) -> str:
    """Все страны языка, сгруппированные по сводному уровню — вход для поисковика."""
    alternates = {code: f"{code}/index.html" for code in LANGS}
    title = strings.get("seo_index_title", "")
    groups: dict[Any, list[str]] = {}
    for iso, entry in summary.items():
        groups.setdefault(entry.get("consensus"), []).append(iso)
    blocks = []
    for level in (3, 2, 1, 0, None):
        isos = sorted(groups.get(level, []), key=lambda i: names.get(i, i))
        if not isos:
            continue
        links = "".join(
            f'<li><a href="{slug_map[i]}.html">{escape(names.get(i, i))}</a></li>' for i in isos
        )
        blocks.append(
            f'<h2 class="l{level}">{escape(_level(strings, level))}</h2><ul class="countries">{links}</ul>'
        )
    return "".join(
        [
            _head(
                lang=lang,
                title=title,
                description=strings.get("seo_index_desc", ""),
                path=alternates[lang],
                site_url=site_url,
                alternates=alternates,
            ),
            _header(lang, alternates, strings),
            f"<h1>{escape(title)}</h1>",
            f'<p class="lead">{escape(strings.get("seo_index_desc", ""))}</p>',
            f'<p class="note">{escape(strings.get("ntf_heuristic", ""))}</p>',
            f'<div class="cta"><a class="btn" href="../">{escape(strings.get("seo_open_map", ""))}</a></div>',
            "".join(blocks),
            _footer(strings, built_at, lang),
        ]
    )


def sitemap(site_url: str, paths: Sequence[str], built_at: str) -> str:
    day = built_at[:10]
    urls = "".join(
        f"<url><loc>{escape(site_url + p)}</loc><lastmod>{day}</lastmod></url>" for p in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
    )
