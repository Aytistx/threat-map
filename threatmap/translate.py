"""Машинный перевод выдержек на языки интерфейса (Argos Translate, офлайн, без ключей).

Это перевод для удобства: в интерфейсе он подписан как машинный, оригинал
доступен рядом и по ссылке на сайт МИДа. Если Argos не установлен или упал —
карта строится без переводов, это не ошибка сборки.

Переводы кэшируются по sha256 (язык, текст): каждый текст переводится один раз,
кэш между запусками хранит actions/cache.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from threatmap.core.models import Advisory

log = logging.getLogger("threatmap.translate")

UI_LANGS = ("en", "ru", "uk")
# Язык выдержки по источнику: немецкий МИД пишет по-немецки, остальные по-английски
SOURCE_LANG = {"us": "en", "uk": "en", "ca": "en", "de": "de", "easa": "en", "il_nsc": "en"}
# Прямые пары Argos; остальное — через английский
DIRECT_PAIRS = {("en", "ru"), ("en", "uk"), ("de", "en")}

TranslateFn = Callable[[str, str, str], str]  # (text, from, to) -> перевод


def cache_key(text: str, src: str, dst: str) -> str:
    return hashlib.sha256(f"{src}>{dst}\n{text}".encode()).hexdigest()


def route(src: str, dst: str) -> list[tuple[str, str]]:
    """Цепочка пар для перевода src→dst; пустая, если перевод не нужен."""
    if src == dst:
        return []
    if (src, dst) in DIRECT_PAIRS:
        return [(src, dst)]
    return [(src, "en"), ("en", dst)]


def translate_one(text: str, src: str, dst: str, fn: TranslateFn, cache: dict[str, str]) -> str:
    current = text
    for a, b in route(src, dst):
        key = cache_key(current, a, b)
        if key not in cache:
            cache[key] = fn(current, a, b)
        current = cache[key]
    return current


def translate_excerpts(
    advisories: Iterable[Advisory], fn: TranslateFn, cache: dict[str, str]
) -> dict[tuple[str, str], dict[str, str]]:
    """{(source, country): {lang: перевод}} — только языки, отличные от языка оригинала."""
    out: dict[tuple[str, str], dict[str, str]] = {}
    for adv in advisories:
        if not adv.excerpt:
            continue
        src = SOURCE_LANG.get(adv.source, "en")
        out[(adv.source, adv.country)] = {
            lang: translate_one(adv.excerpt, src, lang, fn, cache)
            for lang in UI_LANGS
            if lang != src
        }
    return out


def load_cache(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def save_cache(path: Path, cache: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def argos_translator() -> TranslateFn | None:
    """Готовит Argos: ставит недостающие пары. None — если Argos недоступен."""
    try:
        import argostranslate.package as pkg  # type: ignore[import-not-found,import-untyped,unused-ignore]
        import argostranslate.translate as tr  # type: ignore[import-not-found,import-untyped,unused-ignore]
    except ImportError:
        log.warning("argostranslate не установлен — без переводов")
        return None
    try:
        installed = {(p.from_code, p.to_code) for p in pkg.get_installed_packages()}
        missing = DIRECT_PAIRS - installed
        if missing:
            pkg.update_package_index()
            for p in pkg.get_available_packages():
                if (p.from_code, p.to_code) in missing:
                    log.info("ставим модель Argos %s→%s", p.from_code, p.to_code)
                    pkg.install_from_path(p.download())
    except Exception as exc:  # сеть/индекс Argos — не повод ронять сборку карты
        log.warning("модели Argos не установлены: %s", exc)
        return None

    def fn(text: str, src: str, dst: str) -> str:
        return str(tr.translate(text, src, dst))

    return fn
