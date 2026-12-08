"""Фразы МИДов об отдельных районах страны: «уровень + текст», без I/O.

Это не карта регионов, а цитаты самих МИДов («не ехать: Крым, 50 км от границы
с Беларусью…»): МИДы описывают районы словами, и честнее показать формулировку,
чем рисовать границы. Уровень каждой фразы — по стандартным глаголам каждого МИДа
(ЭВРИСТИКА по шаблонам), поэтому в карточке рядом всегда ссылка на первоисточник.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from threatmap.core.models import MAX_LEVEL, MIN_LEVEL, RegionNote
from threatmap.core.normalize import jp_level, nl_color_level, phrase_level
from threatmap.core.text import collapse_ws, sentences, truncate

NOTE_MAX_LEN = 200
# 16, а не 6: по ним рисуется карта районов (UK по Мексике — 14 районов); карточка
# показывает первые 6, остальные — по кнопке
NOTES_MAX = 16


def collect(
    candidates: Iterable[tuple[int | None, str]], *, whole: int | None
) -> tuple[RegionNote, ...]:
    """Отбор фраз: уровень отличается от общего (иначе это не про район), без повторов."""
    seen: set[str] = set()
    notes: list[RegionNote] = []
    for level, raw in candidates:
        text = collapse_ws(raw).strip(" :;,")
        # Неизвестный уровень — не угадываем, фразу пропускаем
        if level is None or not MIN_LEVEL <= level <= MAX_LEVEL:
            continue
        if not text or level == whole:
            continue
        short = truncate(text, NOTE_MAX_LEN)
        if short.lower() in seen:
            continue
        seen.add(short.lower())
        notes.append(RegionNote(level=level, text=short))
        if len(notes) >= NOTES_MAX:
            break
    # Сначала самые строгие районы: их пользователь ищет первыми
    return tuple(sorted(notes, key=lambda n: -n.level))


# --- английский: Госдеп и SafeTravel (Новая Зеландия) ---
_EN_RE = re.compile(
    r"\b(do not travel|avoid all travel|reconsider travel|avoid non-essential travel)"
    r" (?:to|within)\b",
    re.I,
)


def english_sentences(text: str) -> list[tuple[int | None, str]]:
    found: list[tuple[int | None, str]] = []
    for sentence in sentences(text):
        match = _EN_RE.search(sentence)
        if match:
            found.append((phrase_level(match.group(1)), sentence))
    return found


# --- Великобритания: блоки «FCDO advises against … travel to …» + списки под ними ---
_UK_RE = re.compile(r"^FCDO advises against (all but essential|all) travel\b", re.I)
# Пункты списка под «…travel to:» бывают длинными («кроме …»); заголовок
# следующего раздела («Areas where…») или новый совет список обрывает
_UK_LIST_ITEM_MAX = 400
_UK_LIST_MAX = 8
_UK_STOP_RE = re.compile(r"^(?:Areas where|Find out more)", re.I)


def uk_blocks(blocks: Sequence[str]) -> list[tuple[int | None, str]]:
    found: list[tuple[int | None, str]] = []
    for i, block in enumerate(blocks):
        match = _UK_RE.match(block)
        if match is None:
            continue
        level = phrase_level(match.group(1) + " travel")
        text = block
        if block.rstrip().endswith(":"):
            # «…in the following regions:» — сами регионы идут отдельными пунктами списка
            items: list[str] = []
            for j in range(i + 1, min(i + 1 + _UK_LIST_MAX, len(blocks))):
                item = blocks[j]
                if len(item) > _UK_LIST_ITEM_MAX or _UK_RE.match(item) or _UK_STOP_RE.match(item):
                    break
                # Длинное законченное предложение без «кроме» — пояснение, а не пункт списка
                if item.endswith(".") and len(item) > 120 and "except" not in item.lower():
                    break
                # Блок прямо перед новым советом — заголовок следующего района, не пункт списка
                if j + 1 < len(blocks) and _UK_RE.match(blocks[j + 1]):
                    break
                items.append(item.rstrip(":"))
            text = block.rstrip() + " " + ", ".join(items)
        found.append((level, text))
    return found


# --- немецкий: Auswärtiges Amt ---
_DE_RE = re.compile(
    r"\b(?:Vor|Von) Reisen (?:in|nach)\b.*?\bwird (dringend )?(gewarnt|abgeraten)\b"
)
# Заголовки разделов, которые склеиваются с первым предложением
_DE_PREFIX_RE = re.compile(r"^(?:Aktuelles|Sicherheit)(?:\s*-\s*(?:Teil)?[Rr]eisewarnung)?\s+")


def german_sentences(text: str) -> list[tuple[int | None, str]]:
    found: list[tuple[int | None, str]] = []
    for sentence in sentences(text):
        match = _DE_RE.search(sentence)
        if match is None:
            continue
        found.append((phrase_level(match.group(2)), _DE_PREFIX_RE.sub("", sentence)))
    return found


# --- нидерландский: фразы «kleurcode … is rood voor …» ---
_NL_RE = re.compile(r"kleurcode[^.]*?\b(groen|geel|oranje|rood)\b", re.I)
_NL_PREFIX_RE = re.compile(r"^\s*In het kort\s*")


def dutch_sentences(text: str) -> list[tuple[int | None, str]]:
    found: list[tuple[int | None, str]] = []
    for sentence in sentences(text):
        match = _NL_RE.search(sentence)
        if match:
            found.append((nl_color_level(match.group(1)), _NL_PREFIX_RE.sub("", sentence)))
    return found


# --- японский: вводный абзац 危険情報 («…地域…危険レベル３…») ---
_JA_RE = re.compile(r"レベル\s*([1-4１-４])")
_JA_FW = str.maketrans("１２３４", "1234")


def japanese_sentences(text: str) -> list[tuple[int | None, str]]:
    found: list[tuple[int | None, str]] = []
    for part in text.replace("●", "。").split("。"):
        levels = [jp_level(int(m.translate(_JA_FW))) for m in _JA_RE.findall(part)]
        if levels and "全土" not in part:
            # В одной фразе бывает «с уровня 2 на уровень 1» — берём последний упомянутый
            found.append((levels[-1], part.strip() + "。"))
    return found
