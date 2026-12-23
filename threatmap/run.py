"""Точка входа: сбор всех источников → сборка site/data/*.json.

python -m threatmap.run [--out site/data]

Падение одного источника не валит запуск: оно попадает в meta.json,
а карта строится по остальным.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import json
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from threatmap import feeds, pages, storage
from threatmap.adapters import (
    at_bmeia,
    ca_gac,
    de_aa,
    easa,
    fi_um,
    gdacs,
    inform,
    jp_mofa,
    nl_bz,
    nz_mfat,
    tw_boca,
    uk_fcdo,
    us_state,
)
from threatmap.core import districts
from threatmap.core.changes import State, detect, drop_blinks, parser_changed, snapshot
from threatmap.core.health import update_health
from threatmap.core.history import level_history
from threatmap.core.models import Advisory, ParseResult, Signal
from threatmap.core.notify import new_disasters
from threatmap.core.view import CountryView, build_views
from threatmap.output import (
    FEED_LIMIT,
    METHODOLOGY_VERSION,
    countries_doc,
    feed_doc,
    fresh_week,
    published_signals,
    recent_by_country,
    signal_to_public,
    split_countries_doc,
)
from threatmap.translate import (
    load_cache,
    opus_translator,
    save_cache,
    translate_evidence,
    translate_excerpts,
    translate_regions,
)

log = logging.getLogger("threatmap")

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "countries.json"
DISTRICTS = ROOT / "config" / "districts.json"
TRANSLATION_CACHE = ROOT / ".cache" / "translations.json"
USER_AGENT = "threat-map/0.2 (+https://github.com/Aytistx/threat-map)"
SITE_URL = "https://aytistx.github.io/threat-map/"
BRAND = "Trip or Skip"
I18N_FILE = ROOT / "site" / "i18n.js"
TIMEOUT_S = 30.0
RETRIES = 2
DETAIL_CONCURRENCY = 8
# Резкое падение числа стран — признак смены формата, а не мира во всём мире
MIN_COUNTRIES = {
    "us": 150,
    "uk": 150,
    "de": 150,
    "ca": 150,
    "nl": 150,
    "nz": 100,
    "fi": 120,
    "tw": 150,
    "at": 150,
    "jp": 150,
    "easa": 3,
}
# GOV.UK ограничивает частоту запросов — не больше нескольких параллельно
UK_CONCURRENCY = 4
# SafeTravel и BMEIA — обычные сайты, не API: страницы стран тянем бережно
NZ_CONCURRENCY = 4
AT_CONCURRENCY = 4
JP_CONCURRENCY = 4


@dataclass
class SourceRun:
    ok: bool = False
    count: int = 0
    errors: list[str] = field(default_factory=list)
    failure: str | None = None


async def _get_json(client: httpx.AsyncClient, url: str) -> Any:
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            last = exc
            await asyncio.sleep(2**attempt)
    raise RuntimeError(f"{url}: {last}")


async def _collect_us(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    raw = await _get_json(client, us_state.URL)
    return us_state.parse(
        raw,
        fetched_at=now,
        iso3_to_iso2=cfg["iso3_to_iso2"],
        overrides=cfg["us_link_overrides"],
    )


async def _collect_de(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    raw = await _get_json(client, de_aa.LIST_URL)
    ids = raw.get("response", {}).get("contentList", []) if isinstance(raw, dict) else []
    sem = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def one(content_id: str) -> tuple[str, Any]:
        async with sem:
            try:
                return content_id, await _get_json(client, de_aa.DETAIL_URL.format(id=content_id))
            except RuntimeError as exc:
                # Без деталей страна всё равно получает уровень, теряется только выдержка
                log.warning("DE detail %s: %s", content_id, exc)
                return content_id, None

    details = dict(await asyncio.gather(*(one(str(i)) for i in ids)))
    return de_aa.parse(raw, details=details, fetched_at=now)


async def _collect_uk(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    index = await _get_json(client, uk_fcdo.INDEX_URL)
    entries = uk_fcdo.parse_index(index)
    sem = asyncio.Semaphore(UK_CONCURRENCY)

    async def one(slug: str) -> tuple[str, Any]:
        async with sem:
            try:
                return slug, await _get_json(client, uk_fcdo.COUNTRY_API.format(slug=slug))
            except RuntimeError as exc:
                log.warning("UK %s: %s", slug, exc)
                return slug, None

    pages = dict(await asyncio.gather(*(one(e.slug) for e in entries)))
    countries = {slug: raw for slug, raw in pages.items() if raw is not None}
    return uk_fcdo.parse(
        index, countries=countries, slug_to_iso2=cfg["uk_slug_to_iso2"], fetched_at=now
    )


async def _collect_ca(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    return ca_gac.parse(await _get_json(client, ca_gac.URL), fetched_at=now)


async def _collect_nl(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    entries: list[Any] = []
    for page in range(nl_bz.MAX_PAGES):
        url = nl_bz.LIST_URL.format(offset=page * nl_bz.PAGE_ROWS, rows=nl_bz.PAGE_ROWS)
        chunk = await _get_json(client, url)
        if not isinstance(chunk, list):
            raise ValueError(f"NL: страница {page} не массив")
        entries += chunk
        if len(chunk) < nl_bz.PAGE_ROWS:
            break
    return nl_bz.parse(entries, fetched_at=now, iso3_to_iso2=cfg["iso3_to_iso2"])


async def _collect_nz(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    index = nz_mfat.parse_index((await _get_bytes(client, nz_mfat.LIST_URL)).decode("utf-8"))
    urls = {
        u
        for e in index
        if e.get("adviceLevel") != nz_mfat.NOT_COVERED and (u := nz_mfat.detail_url(e))
    }
    sem = asyncio.Semaphore(NZ_CONCURRENCY)

    async def one(url: str) -> tuple[str, str | None]:
        async with sem:
            try:
                return url, (await _get_bytes(client, url)).decode("utf-8", "replace")
            except RuntimeError as exc:
                # Без страницы страна остаётся с уровнем, теряется выдержка
                log.warning("NZ %s: %s", url, exc)
                return url, None

    details = dict(await asyncio.gather(*(one(u) for u in sorted(urls))))
    return nz_mfat.parse(index, details=details, fetched_at=now)


async def _collect_fi(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    page = (await _get_bytes(client, fi_um.URL)).decode("utf-8", "replace")
    return fi_um.parse(page, fetched_at=now)


async def _collect_tw(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    page = (await _get_bytes(client, tw_boca.URL)).decode("utf-8", "replace")
    return tw_boca.parse(page, name_to_iso2=cfg["en_name_to_iso2"], fetched_at=now)


async def _collect_at(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    index = at_bmeia.parse_index((await _get_bytes(client, at_bmeia.LIST_URL)).decode("utf-8"))
    sem = asyncio.Semaphore(AT_CONCURRENCY)

    async def one(slug: str) -> tuple[str, str | None]:
        async with sem:
            try:
                url = at_bmeia.COUNTRY_URL.format(slug=slug)
                return slug, (await _get_bytes(client, url)).decode("utf-8", "replace")
            except RuntimeError as exc:
                log.warning("AT %s: %s", slug, exc)
                return slug, None

    pages = dict(await asyncio.gather(*(one(s) for s in sorted(index))))
    return at_bmeia.parse(index, pages=pages, fetched_at=now)


async def _collect_jp(client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]) -> ParseResult:
    codes: dict[str, str] = cfg["jp_code_to_iso2"]
    sem = asyncio.Semaphore(JP_CONCURRENCY)

    async def one(code: str) -> tuple[str, str | None]:
        async with sem:
            try:
                url = jp_mofa.COUNTRY_URL.format(code=code)
                return code, (await _get_bytes(client, url)).decode("utf-8", "replace")
            except RuntimeError as exc:
                log.warning("JP %s: %s", code, exc)
                return code, None

    files = dict(await asyncio.gather(*(one(c) for c in sorted(codes))))
    return jp_mofa.parse(
        files,
        code_to_iso2=codes,
        fetched_at=now,
        outside_scale=cfg.get("jp_outside_scale", {}),
    )


async def _collect_easa(
    client: httpx.AsyncClient, now: datetime, cfg: dict[str, Any]
) -> ParseResult:
    raw = await _get_json(client, easa.URL)
    return easa.parse(raw, name_to_iso2=cfg["easa_name_to_iso2"], fetched_at=now)


Collector = Callable[[httpx.AsyncClient, datetime, dict[str, Any]], Awaitable[ParseResult]]
COLLECTORS: dict[str, Collector] = {
    "us": _collect_us,
    "uk": _collect_uk,
    "de": _collect_de,
    "ca": _collect_ca,
    "nl": _collect_nl,
    "nz": _collect_nz,
    "fi": _collect_fi,
    "tw": _collect_tw,
    "at": _collect_at,
    "jp": _collect_jp,
    "easa": _collect_easa,
}


async def collect(
    now: datetime, cfg: dict[str, Any]
) -> tuple[list[Advisory], dict[str, SourceRun]]:
    runs = {name: SourceRun() for name in COLLECTORS}
    advisories: list[Advisory] = []
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    async with httpx.AsyncClient(
        headers=headers, timeout=TIMEOUT_S, follow_redirects=True
    ) as client:
        results = await asyncio.gather(
            *(fn(client, now, cfg) for fn in COLLECTORS.values()), return_exceptions=True
        )
    for name, result in zip(COLLECTORS, results, strict=True):
        run = runs[name]
        if isinstance(result, BaseException):
            run.failure = f"{type(result).__name__}: {result}"
            continue
        run.errors = list(result.errors)
        run.count = len(result.advisories)
        if run.count < MIN_COUNTRIES.get(name, 0):
            run.failure = f"слишком мало стран: {run.count}"
            continue
        run.ok = True
        advisories.extend(result.advisories)
    return advisories, runs


INFORM_CACHE = "inform.json"


async def _get_bytes(client: httpx.AsyncClient, url: str) -> bytes:
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            resp = await client.get(url)
            resp.raise_for_status()
            return resp.content
        except httpx.HTTPError as exc:
            last = exc
            await asyncio.sleep(2**attempt)
    raise RuntimeError(f"{url}: {last!r}")  # repr: у таймаутов httpx пустой str


async def _collect_inform(
    cached: inform.InformLayer | None, cfg: dict[str, Any]
) -> inform.InformLayer:
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(
        headers=headers, timeout=TIMEOUT_S * 2, follow_redirects=True
    ) as client:
        page = (await _get_bytes(client, inform.PAGE_URL)).decode("utf-8", "replace")
        url = inform.latest_xlsx_url(page)
        # Выпуск дважды в год: XLSX (~2.5 МБ) качаем только при смене ссылки
        if cached is not None and cached.url == url:
            return cached
        data = await _get_bytes(client, url)
    return inform.parse_xlsx(data, iso3_to_iso2=cfg["iso3_to_iso2"], url=url)


def _inform(state_dir: Path | None, cfg: dict[str, Any]) -> inform.InformLayer | None:
    """Слой INFORM; при сбое — прошлый выпуск из кэша (данные полугодовые, это не устаревание)."""
    cache_path = state_dir / INFORM_CACHE if state_dir is not None else None
    cached = None
    if cache_path is not None and cache_path.exists():
        try:
            cached = inform.layer_from_dict(json.loads(cache_path.read_text(encoding="utf-8")))
        except ValueError:
            cached = None
    try:
        layer = asyncio.run(_collect_inform(cached, cfg))
    except Exception as exc:  # слой дополнительный: карта МИДов важнее
        log.warning("INFORM: %s", exc)
        return cached
    for err in layer.errors[:20]:
        log.info("  INFORM %s", err)
    if cache_path is not None and layer is not cached:
        _write_json(cache_path, layer.to_dict())
    log.info("INFORM: %s, стран %d", layer.release, len(layer.countries))
    return layer


# Цитат в ленте немного (≤100 событий + карточки за 30 дней), отдельный лимит,
# чтобы они не ждали, пока доберутся все выдержки
EVIDENCE_BUDGET = 300
# Фразы о районах: их много (до 6 на источник), догружаются за несколько запусков
REGIONS_BUDGET = 500

TextTr = dict[str, dict[str, str]]
Translated = tuple[dict[tuple[str, str], dict[str, str]], TextTr, TextTr]


async def _fetch_gdacs() -> str:
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S, follow_redirects=True
    ) as client:
        return (await _get_bytes(client, gdacs.URL)).decode("utf-8", "replace")


def _gdacs(cfg: dict[str, Any], now: datetime) -> list[gdacs.Event] | None:
    """События GDACS; None — фид недоступен (слой просто не показывается)."""
    try:
        events, errors = gdacs.parse(
            asyncio.run(_fetch_gdacs()),
            iso3_to_iso2=cfg["iso3_to_iso2"],
            name_to_iso2=cfg["en_name_to_iso2"],
            now=now,
        )
    except Exception as exc:  # слой дополнительный: карта МИДов важнее
        log.warning("GDACS: %s", exc)
        return None
    for err in errors[:20]:
        log.info("  %s", err)
    log.info("GDACS: событий %d", len(events))
    return events


def _translate(advisories: list[Advisory], signals: list[Signal]) -> Translated:
    """Переводы выдержек карточек и цитат ленты; при любом сбое — карта без переводов."""
    fn = opus_translator()
    if fn is None:
        return {}, {}, {}
    cache = load_cache(TRANSLATION_CACHE)
    before = len(cache)
    excerpts: dict[tuple[str, str], dict[str, str]] = {}
    evidence: TextTr = {}
    region_tr: TextTr = {}
    try:
        excerpts = translate_excerpts(advisories, fn, cache)
        evidence = translate_evidence(signals, fn, cache, EVIDENCE_BUDGET)
        region_tr = translate_regions(advisories, fn, cache, REGIONS_BUDGET)
    except Exception as exc:  # перевод — удобство; карта важнее
        log.warning("перевод не удался: %s", exc)
    finally:
        save_cache(TRANSLATION_CACHE, cache)
    log.info("переводы: %d в кэше, новых %d", len(cache), len(cache) - before)
    return excerpts, evidence, region_tr


# Когда начали вести источники, подключённые до появления поля since в state.json
_KNOWN_SINCE = {
    **dict.fromkeys(("us", "uk", "de", "ca", "easa"), datetime(2026, 12, 3, tzinfo=UTC)),
    **dict.fromkeys(("nl", "nz", "fi", "tw", "at", "jp"), datetime(2026, 12, 4, tzinfo=UTC)),
}


def _sources_since(prev: State, current: set[str], now: datetime) -> dict[str, datetime]:
    """Дата начала истории по каждому источнику: из прошлого снимка, иначе — сейчас."""
    known = dict(prev.since)
    for key in prev.advisories:
        src = key.split(":")[0]
        known.setdefault(src, _KNOWN_SINCE.get(src, now))
    for src in current:
        known.setdefault(src, now)
    return known


def _attach_history(
    details: dict[str, dict[str, Any]],
    views: dict[str, CountryView],
    signals: list[Signal],
    since: dict[str, datetime],
    now: datetime,
) -> None:
    for code, view in views.items():
        current = {a.source: a.reading.level for a in view.advisories}
        history = level_history(signals, country=code, current=current, since=since, now=now)
        details[code]["history"] = {
            src: [
                {"from": s.start.isoformat(), "to": s.end.isoformat(), "level": s.level}
                for s in segments
            ]
            for src, segments in history.items()
        }


def _attach_districts(details: dict[str, dict[str, Any]], views: dict[str, CountryView]) -> None:
    """Карта районов для стран из config/districts.json (пилот 08.12.2026: TR EG TH MX IN)."""
    raw = json.loads(DISTRICTS.read_text(encoding="utf-8"))
    for code, rules in districts.rules_from_config(raw).items():
        view = views.get(code)
        if view is None or code not in details:
            continue
        doc = districts.build(rules, {a.source: a.regions for a in view.advisories})
        details[code]["districts"] = {**doc, "checked": raw["checked"]}
        if doc["stale"]:
            log.warning("районы %s: тексты МИДов изменились, не рисуем: %s", code, doc["stale"])


def _write_country_files(directory: Path, details: dict[str, dict[str, Any]]) -> None:
    # Старые файлы стран, которых больше нет в данных, иначе карта откроет устаревшую карточку
    if directory.exists():
        for old in directory.glob("*.json"):
            if old.stem not in details:
                old.unlink()
    for code, data in details.items():
        _write_json(directory / f"{code}.json", data)


def _log_sizes(out: Path) -> None:
    """Размеры отдаваемых файлов: карта открывается на телефоне, это стоит видеть в журнале."""
    for path in sorted(out.glob("*.json")):
        log.info("размер %s: %.0f КБ", path.name, path.stat().st_size / 1024)
    files = list((out / "country").glob("*.json"))
    if files:
        sizes = sorted(p.stat().st_size for p in files)
        log.info(
            "файлы стран: %d, медиана %.1f КБ, максимум %.1f КБ",
            len(sizes),
            sizes[len(sizes) // 2] / 1024,
            sizes[-1] / 1024,
        )


def _ui_strings(lang: str) -> dict[str, str]:
    """Строки интерфейса из i18n.js — чтобы RSS говорил теми же фразами, что карта."""
    src = I18N_FILE.read_text(encoding="utf-8")
    body = src[src.index("{") : src.rindex("}") + 1]
    data: dict[str, dict[str, str]] = json.loads(body)
    return data[lang]


def _write_pages(
    site: Path,
    summary: dict[str, dict[str, Any]],
    details: dict[str, dict[str, Any]],
    now: datetime,
) -> None:
    """site/<язык>/<страна>.html + индекс по языку + sitemap.xml."""
    built_at = now.isoformat()
    slug_map = pages.slugs(summary)
    paths: list[str] = []
    for lang in pages.LANGS:
        strings = _ui_strings(lang)
        names = pages.country_names(summary, lang)
        directory = site / lang
        directory.mkdir(parents=True, exist_ok=True)
        for old in directory.glob("*.html"):
            old.unlink()  # страна пропала из данных — страница не должна висеть со старым уровнем
        for iso, entry in summary.items():
            html = pages.country_page(
                iso,
                lang=lang,
                name=names[iso],
                detail=details.get(iso, {}),
                summary=entry,
                strings=strings,
                site_url=SITE_URL,
                slug_map=slug_map,
                built_at=built_at,
            )
            (directory / f"{slug_map[iso]}.html").write_text(html, encoding="utf-8")
            paths.append(f"{lang}/{slug_map[iso]}.html")
        index = pages.index_page(
            lang=lang,
            summary=summary,
            names=names,
            strings=strings,
            site_url=SITE_URL,
            slug_map=slug_map,
            built_at=built_at,
        )
        (directory / "index.html").write_text(index, encoding="utf-8")
        paths.append(f"{lang}/index.html")
    (site / "sitemap.xml").write_text(pages.sitemap(SITE_URL, paths, built_at), encoding="utf-8")
    log.info("страниц стран: %d", len(paths))


def _write_feeds(
    out: Path,
    signals: list[Signal],
    codes: list[str],
    names: dict[str, str],
    now: datetime,
) -> None:
    strings = _ui_strings("en")
    public = [
        signal_to_public(s) for s in sorted(signals, key=lambda s: s.detected_at, reverse=True)
    ]
    render = functools.partial(
        feeds.rss, site_url=SITE_URL, built_at=now, strings=strings, names=names
    )
    (out / "feed.xml").write_text(
        render(
            public[:FEED_LIMIT],
            title=f"{BRAND}: what changed",
            description=strings["subtitle"],
            self_url=f"{SITE_URL}data/feed.xml",
        ),
        encoding="utf-8",
    )
    per_country = feeds.by_country(public)
    directory = out / "feed"
    directory.mkdir(parents=True, exist_ok=True)
    # Лента есть у каждой страны, даже без событий: подписаться можно заранее
    for code in codes:
        name = names.get(code, code)
        (directory / f"{code}.xml").write_text(
            render(
                per_country.get(code, []),
                title=f"{BRAND}: {name}",
                description=f"Changes in official travel advice for {name}",
                self_url=f"{SITE_URL}data/feed/{code}.xml",
            ),
            encoding="utf-8",
        )


GDACS_SEEN_FILE = "gdacs_seen.json"
HEALTH_FILE = "health.json"


def _update_health(state: Path, runs: dict[str, Any], now: datetime) -> None:
    """Сбои подряд по каждому источнику — для сторожа (threatmap/watchdog.py)."""
    path = state / HEALTH_FILE
    prev = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    health = update_health(prev, {name: (r.ok, r.failure) for name, r in runs.items()}, now)
    path.write_text(json.dumps(health, ensure_ascii=False, indent=1), encoding="utf-8")


def _new_disasters(
    state: Path | None, events: list[gdacs.Event] | None, now: datetime
) -> list[dict[str, Any]]:
    """Новые бедствия GDACS для рассылки (Plus). В ленту и changes.jsonl они не пишутся:
    это отдельный слой, не оценка МИДов. Увиденные id храним в ветке data."""
    if state is None or events is None:
        return []
    path = state / GDACS_SEEN_FILE
    seen = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    fresh, seen = new_disasters([asdict(e) for e in events], seen, now)
    path.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    return fresh


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "data")
    parser.add_argument("--state", type=Path, default=None, help="папка истории (ветка data)")
    parser.add_argument(
        "--no-translate", action="store_true", help="собрать без машинного перевода"
    )
    parser.add_argument(
        "--pages",
        type=Path,
        default=None,
        help="папка сайта для статических страниц стран (для поисковиков)",
    )
    parser.add_argument(
        "--notify-out",
        type=Path,
        default=None,
        help="куда записать изменения этого запуска для рассылки подписчикам",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    now = datetime.now(UTC)
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    advisories, runs = asyncio.run(collect(now, cfg))
    for name, run in runs.items():
        log.info(
            "%s ok=%s count=%d errors=%d %s",
            name,
            run.ok,
            run.count,
            len(run.errors),
            run.failure or "",
        )
        for err in run.errors[:20]:
            log.info("  %s", err)

    if not any(r.ok for r in runs.values()):
        log.error("все источники упали — старые данные не перезаписываем")
        return 1
    views = build_views(advisories)
    consensus = {code: v.score.consensus_level for code, v in views.items()}
    signals: list[Signal] = []
    new_signals: list[Signal] = []
    since: dict[str, datetime] = {}
    if args.state is not None:
        # Источник, упавший в этом запуске, не должен выглядеть как «все его страны исчезли»:
        # его прошлый снимок переносим как есть
        prev = storage.load_state(args.state)
        failed = {name for name, run in runs.items() if not run.ok}
        current = snapshot(advisories, consensus)
        kept = {k: v for k, v in prev.advisories.items() if k.split(":")[0] in failed}
        # При упавшем источнике медиана считается по меньшему числу МИДов и может
        # прыгнуть сама по себе — сигналы сводного уровня в таком запуске не даём
        # Новый источник в балле сдвигает медианы по всему миру — это смена
        # методики, а не событие; в первый его запуск сигналы сводного уровня не даём
        prev_sources = {k.split(":")[0] for k in prev.advisories}
        joined = {a.source for a in advisories} - prev_sources if prev_sources else set()
        if joined:
            log.info("новые источники в балле: %s — без сигналов сводного уровня", joined)
        # Поменялся наш разбор источника — медианы тоже сдвигаются не из-за МИДов
        reparsed = parser_changed(prev)
        if reparsed:
            log.info("новая версия разбора: %s — без сигналов уровня по ним", reparsed)
        stable = consensus if not failed and not joined and not reparsed else {}
        new_signals = detect(prev, advisories, stable, at=now)
        storage.append_changes(args.state, new_signals)
        since = _sources_since(prev, {a.source for a in advisories}, now)
        storage.save_state(
            args.state,
            State(
                advisories={**kept, **current.advisories},
                consensus=current.consensus if not failed else prev.consensus,
                since=since,
                # Состав хранится вместе со сводным уровнем, к которому относится
                coverage=current.coverage if not failed else prev.coverage,
            ),
        )
        log.info("новых изменений: %d", len(new_signals))
        signals = drop_blinks(storage.load_changes(args.state))
    translations, evidence_tr, region_tr = (
        _translate(advisories, published_signals(signals, now=now))
        if not args.no_translate
        else ({}, {}, {})
    )
    full_doc = countries_doc(
        views,
        built_at=now,
        translations=translations,
        recent=recent_by_country(signals, now=now, evidence_tr=evidence_tr),
        airspace=[a for a in advisories if a.source == "easa"],
        source_ok={name: r.ok for name, r in runs.items()},
        region_tr=region_tr,
    )
    summary, details = split_countries_doc(full_doc)
    _attach_history(details, views, signals, since, now)
    _attach_districts(details, views)
    _write_json(args.out / "countries.json", summary)
    _write_country_files(args.out / "country", details)
    _write_json(args.out / "changes.json", feed_doc(signals, built_at=now, evidence_tr=evidence_tr))
    _write_feeds(
        args.out,
        signals,
        sorted(summary["countries"]),
        feeds.country_names(cfg["en_name_to_iso2"]),
        now,
    )
    if args.pages is not None:
        _write_pages(args.pages, summary["countries"], details, now)
    inform_layer = _inform(args.state, cfg)
    gdacs_events = _gdacs(cfg, now)
    if gdacs_events is not None:
        _write_json(args.out / "gdacs.json", gdacs.to_doc(gdacs_events, built_at=now))
    if args.notify_out is not None:
        # С переводом цитат: подписчику — на его языке. Вне site/, чтобы не публиковать
        to_notify = [signal_to_public(s, evidence_tr) for s in new_signals]
        to_notify += _new_disasters(args.state, gdacs_events, now)
        _write_json(args.notify_out, to_notify)
    if inform_layer is not None:
        _write_json(args.out / "inform.json", inform_layer.to_dict())
    meta = {
        "built_at": now.isoformat(),
        "methodology": METHODOLOGY_VERSION,
        "sources": {
            name: {"ok": r.ok, "count": r.count, "errors": len(r.errors), "failure": r.failure}
            for name, r in runs.items()
        },
        "gdacs": {"ok": gdacs_events is not None},
        "feed": {"fresh_week": fresh_week(signals, now=now)},
        "inform": {"ok": inform_layer is not None, "release": inform_layer.release}
        if inform_layer is not None
        else {"ok": False},
    }
    _write_json(args.out / "meta.json", meta)
    if args.state is not None:
        _update_health(args.state, runs, now)
    _log_sizes(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
