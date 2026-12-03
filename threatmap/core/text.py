"""Чистые текстовые утилиты: HTML → текст, хэш для детекта смены формулировки, выдержки."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser

_WS_RE = re.compile(r"\s+")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")
_BLOCK_TAGS = frozenset({"p", "br", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "tr"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Блочные теги разделяют предложения; без пробела «Level 2.</p><p>Some» склеится
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(html: str) -> str:
    """HTML → плоский текст с одиночными пробелами (абзацы → пробел)."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    # \xa0 из &nbsp; — тоже пробел, иначе ломается поиск фраз
    return collapse_ws("".join(parts.replace("\xa0", " ") for parts in parser.parts))


def html_blocks(html: str) -> list[str]:
    """HTML → непустые блоки (абзацы, заголовки, пункты списков) в порядке появления."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    raw = "".join(part.replace("\xa0", " ") for part in parser.parts)
    return [b for b in (collapse_ws(chunk) for chunk in raw.split("\n")) if b]


def collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def text_hash(text: str) -> str:
    """sha256 от текста без учёта регистра и пробелов — правки вёрстки не считаются сменой."""
    return hashlib.sha256(collapse_ws(text).lower().encode("utf-8")).hexdigest()


def sentences(text: str) -> list[str]:
    text = collapse_ws(text)
    return _SENTENCE_END_RE.split(text) if text else []


def first_sentence(text: str) -> str:
    parts = sentences(text)
    return parts[0] if parts else ""


def truncate(text: str, max_len: int) -> str:
    """Обрезает по границе слова и ставит «…»; короткий текст возвращает как есть."""
    if max_len < 2:
        raise ValueError("max_len должен быть >= 2")
    text = collapse_ws(text)
    if len(text) <= max_len:
        return text
    cut = text[: max_len - 1]
    space = cut.rfind(" ")
    # Если пробела нет или он слишком близко к началу — режем по символам
    if space > max_len // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + "…"
