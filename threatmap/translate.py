"""Машинный перевод выдержек на языки интерфейса (Opus-MT, Helsinki-NLP, офлайн, без ключей).

en→ru/uk — opus-mt-tc-big-en-zle (одна модель, язык задаётся меткой >>rus<< / >>ukr<<),
en→es — opus-mt-en-es, de→es — opus-mt-de-es (напрямую: двойной перевод хуже),
de→en — opus-mt-de-en, nl→en/es — opus-mt-nl-en/-nl-es; немецкий и
нидерландский на ru/uk идут через английский; ja→en/es — opus-mt-ja-en/-ja-es.

Это перевод для удобства: в интерфейсе он подписан как машинный, оригинал
доступен рядом и по ссылке на сайт МИДа. Если модели недоступны — карта
строится без переводов, это не ошибка сборки.

Переводы кэшируются по sha256 (движок, пара, текст): каждый текст переводится
один раз, кэш между запусками хранит actions/cache. Смена движка = новый ключ,
старые переводы не подмешиваются.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from threatmap.core.models import Advisory, Signal

log = logging.getLogger("threatmap.translate")

ENGINE = "opus-mt-v1"
UI_LANGS = ("en", "es", "ru", "uk")
# Язык выдержки по источнику: немецкий МИД пишет по-немецки, остальные по-английски
SOURCE_LANG = {
    "us": "en",
    "uk": "en",
    "ca": "en",
    "de": "de",
    "nl": "nl",
    "nz": "en",
    "fi": "fi",  # выдержек нет — переводить нечего
    "tw": "zh",  # выдержек нет, но названия районов — по-китайски
    "at": "de",
    "jp": "ja",
    "easa": "en",
    "il_nsc": "en",
}
DIRECT_PAIRS = {
    ("en", "ru"),
    ("en", "uk"),
    ("en", "es"),
    ("de", "en"),
    ("de", "es"),
    ("nl", "en"),
    ("nl", "es"),
    ("ja", "en"),
    ("ja", "es"),
    ("zh", "en"),
}
BATCH = 16
# Потолок новых переводов за запуск: на CPU раннера GitHub первый полный перевод
# идёт часами; остаток доберётся следующими запусками (до тех пор — оригинал)
MAX_NEW_PER_RUN = 700

# (тексты, from, to) -> переводы в том же порядке
BatchFn = Callable[[Sequence[str], str, str], list[str]]


def cache_key(text: str, src: str, dst: str) -> str:
    return hashlib.sha256(f"{ENGINE}|{src}>{dst}\n{text}".encode()).hexdigest()


def route(src: str, dst: str) -> list[tuple[str, str]]:
    """Цепочка пар для перевода src→dst; пустая, если перевод не нужен."""
    if src == dst:
        return []
    if (src, dst) in DIRECT_PAIRS:
        return [(src, dst)]
    return [(src, "en"), ("en", dst)]


def translate_many(
    requests: Iterable[tuple[str, str, str]],
    fn: BatchFn,
    cache: dict[str, str],
    budget: int = MAX_NEW_PER_RUN,
) -> dict[tuple[str, str, str], str]:
    """Переводит (текст, from, to) пачками по парам; промежуточный английский тоже кэшируется."""
    reqs = list(dict.fromkeys(requests))
    current = {r: r[0] for r in reqs}
    # Выравниваем маршруты по последнему шагу: прямые en→ru и «немецкий через
    # английский» уходят в модель одной пачкой
    routes: dict[tuple[str, str, str], list[tuple[str, str] | None]] = {}
    for r in reqs:
        steps: list[tuple[str, str] | None] = list(route(r[1], r[2]))
        padding: list[tuple[str, str] | None] = [None] * (2 - len(steps))
        routes[r] = padding + steps
    for hop in range(2):
        by_pair: dict[tuple[str, str], list[str]] = defaultdict(list)
        for r in reqs:
            step = routes[r][hop]
            if step is not None and cache_key(current[r], *step) not in cache:
                by_pair[step].append(current[r])
        # Бюджет шага делим поровну между парами: иначе весь лимит уходит на
        # первую пару (en→ru), а украинский не получает ничего
        share = max(budget, 0) // max(len(by_pair), 1)
        for (a, b), texts in by_pair.items():
            unique = list(dict.fromkeys(texts))[:share]
            budget -= len(unique)
            try:
                for i in range(0, len(unique), BATCH):
                    chunk = unique[i : i + BATCH]
                    for text, out in zip(chunk, fn(chunk, a, b), strict=True):
                        cache[cache_key(text, a, b)] = out
            except Exception as exc:
                # Сломанная пара (нет модели, сбой загрузки) не должна лишать
                # переводов остальные языки: её тексты останутся в оригинале
                log.warning("перевод %s→%s не удался: %s", a, b, exc)
        for r in list(reqs):
            step = routes[r][hop]
            if step is None:
                continue
            k = cache_key(current[r], *step)
            if k in cache:
                current[r] = cache[k]
            else:
                # Не влезло в бюджет — запрос выпадает, в интерфейсе останется оригинал
                reqs.remove(r)
                del current[r]
    return current


def translate_excerpts(
    advisories: Iterable[Advisory], fn: BatchFn, cache: dict[str, str]
) -> dict[tuple[str, str], dict[str, str]]:
    """{(source, country): {lang: перевод}} — только языки, отличные от языка оригинала."""
    items = [a for a in advisories if a.excerpt]
    requests = [
        (a.excerpt, SOURCE_LANG.get(a.source, "en"), lang)
        for a in items
        for lang in UI_LANGS
        if lang != SOURCE_LANG.get(a.source, "en")
    ]
    done = translate_many(requests, fn, cache)
    out: dict[tuple[str, str], dict[str, str]] = {}
    for a in items:
        src = SOURCE_LANG.get(a.source, "en")
        langs = {
            lang: done[(a.excerpt, src, lang)]
            for lang in UI_LANGS
            if lang != src and (a.excerpt, src, lang) in done
        }
        if langs:
            out[(a.source, a.country)] = langs
    return out


def translate_texts(
    items: Iterable[tuple[str, str]], fn: BatchFn, cache: dict[str, str], budget: int
) -> dict[str, dict[str, str]]:
    """{текст: {язык: перевод}} для пар (текст, язык оригинала)."""
    texts = dict(items)
    requests = [(t, src, lang) for t, src in texts.items() for lang in UI_LANGS if lang != src]
    done = translate_many(requests, fn, cache, budget)
    out: dict[str, dict[str, str]] = {}
    for (text, _src, lang), tr in done.items():
        out.setdefault(text, {})[lang] = tr
    return out


def translate_evidence(
    signals: Iterable[Signal], fn: BatchFn, cache: dict[str, str], budget: int
) -> dict[str, dict[str, str]]:
    """{цитата: {язык: перевод}} для цитат ленты; язык оригинала — по источнику сигнала."""
    items = ((s.evidence, SOURCE_LANG.get(s.source or "", "en")) for s in signals if s.evidence)
    return translate_texts(items, fn, cache, budget)


def translate_regions(
    advisories: Iterable[Advisory], fn: BatchFn, cache: dict[str, str], budget: int
) -> dict[str, dict[str, str]]:
    """{фраза о районе: {язык: перевод}}; язык оригинала — по источнику."""
    items = ((note.text, SOURCE_LANG.get(a.source, "en")) for a in advisories for note in a.regions)
    return translate_texts(items, fn, cache, budget)


def load_cache(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def save_cache(path: Path, cache: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


_MODELS = {
    ("en", "ru"): ("Helsinki-NLP/opus-mt-tc-big-en-zle", ">>rus<< "),
    ("en", "uk"): ("Helsinki-NLP/opus-mt-tc-big-en-zle", ">>ukr<< "),
    ("en", "es"): ("Helsinki-NLP/opus-mt-en-es", ""),
    ("de", "en"): ("Helsinki-NLP/opus-mt-de-en", ""),
    ("de", "es"): ("Helsinki-NLP/opus-mt-de-es", ""),
    ("nl", "en"): ("Helsinki-NLP/opus-mt-nl-en", ""),
    ("nl", "es"): ("Helsinki-NLP/opus-mt-nl-es", ""),
    ("ja", "en"): ("Helsinki-NLP/opus-mt-ja-en", ""),
    ("ja", "es"): ("Helsinki-NLP/opus-mt-ja-es", ""),
    ("zh", "en"): ("Helsinki-NLP/opus-mt-zh-en", ""),
}


def opus_translator() -> BatchFn | None:
    """Ленивая загрузка моделей Opus-MT. None — если transformers/torch недоступны."""
    try:
        import torch  # type: ignore[import-not-found,import-untyped,unused-ignore]
        from transformers import (  # type: ignore[import-not-found,import-untyped,unused-ignore]
            MarianMTModel,
            MarianTokenizer,
        )
    except ImportError:
        log.warning("transformers/torch не установлены — без переводов")
        return None

    loaded: dict[str, tuple[Any, Any]] = {}

    def get(name: str) -> tuple[Any, Any]:
        if name not in loaded:
            log.info("загружаем модель %s", name)
            loaded[name] = (
                MarianTokenizer.from_pretrained(name),
                MarianMTModel.from_pretrained(name),
            )
        return loaded[name]

    def fn(texts: Sequence[str], src: str, dst: str) -> list[str]:
        name, prefix = _MODELS[(src, dst)]
        tok, model = get(name)
        batch = tok([prefix + t for t in texts], return_tensors="pt", padding=True, truncation=True)
        with torch.no_grad():
            out = model.generate(**batch, max_new_tokens=512, num_beams=1)
        return [str(s) for s in tok.batch_decode(out, skip_special_tokens=True)]

    return fn
