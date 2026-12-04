from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

SourceId = Literal["us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp", "easa", "il_nsc"]

MIN_LEVEL = 0
MAX_LEVEL = 3

_ISO_ALPHA2_RE = re.compile(r"^[A-Z]{2}$")


class SignalKind(StrEnum):
    LEVEL_UP = "level_up"
    LEVEL_DOWN = "level_down"
    CONSENSUS_UP = "consensus_up"
    STAFF_DEPARTURE = "staff_departure"
    EMBASSY_SUSPENDED = "embassy_suspended"
    LEAVE_NOW = "leave_now"
    AIRSPACE = "airspace"
    WORDING_CHANGED = "wording_changed"


class Strength(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


def _check_level(value: int | None, field: str) -> None:
    # bool — подкласс int, без явной проверки True прошёл бы как уровень 1
    if value is None:
        return
    if isinstance(value, bool) or not MIN_LEVEL <= value <= MAX_LEVEL:
        raise ValueError(f"{field} вне шкалы {MIN_LEVEL}..{MAX_LEVEL}: {value!r}")


def _check_aware(value: datetime | None, field: str) -> None:
    # Наивные datetime в истории дают тихие сдвиги на часовой пояс раннера
    if value is not None and value.utcoffset() is None:
        raise ValueError(f"{field} должен быть timezone-aware")


@dataclass(frozen=True, slots=True)
class LevelReading:
    """Уровень источника на общей шкале 0..3.

    level — уровень для страны целиком (идёт в сводный балл).
    partial_level — максимальный уровень по отдельным регионам, если он выше
    общего и источник его сообщает. has_partial=True при partial_level=None
    значит «региональные предупреждения есть, но их уровень неизвестен».
    level=None — источник ответил, но уровень не распознан.
    """

    level: int | None
    partial_level: int | None = None
    has_partial: bool = False

    def __post_init__(self) -> None:
        _check_level(self.level, "level")
        _check_level(self.partial_level, "partial_level")
        if self.partial_level is not None and not self.has_partial:
            raise ValueError("partial_level задан без has_partial")
        if (
            self.level is not None
            and self.partial_level is not None
            and self.partial_level <= self.level
        ):
            raise ValueError("partial_level должен быть выше level, иначе он ничего не добавляет")


@dataclass(frozen=True, slots=True)
class RegionNote:
    """Фраза МИДа об отдельном районе страны и её уровень по нашей шкале."""

    level: int
    text: str

    def __post_init__(self) -> None:
        _check_level(self.level, "level")


@dataclass(frozen=True, slots=True)
class Advisory:
    source: SourceId
    country: str  # ISO 3166-1 alpha-2
    raw_level: str  # как у источника, для показа рядом с нормализованным
    reading: LevelReading
    text: str  # очищенная секция безопасности
    text_hash: str  # sha256 нормализованного текста
    url: str
    published_at: datetime | None
    fetched_at: datetime
    # Короткая выдержка «почему» для карточки: публикуем её, а не весь текст
    excerpt: str = ""
    # Коды причин (эвристика по ключевым словам), перевод — во фронте
    reason_tags: tuple[str, ...] = ()
    # Районы с другим уровнем — цитаты МИДа (core/regions.py)
    regions: tuple[RegionNote, ...] = ()

    def __post_init__(self) -> None:
        if not _ISO_ALPHA2_RE.match(self.country):
            raise ValueError(f"country должен быть ISO alpha-2: {self.country!r}")
        _check_aware(self.published_at, "published_at")
        _check_aware(self.fetched_at, "fetched_at")


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Итог разбора ответа источника: распознанное и то, что пропущено с причиной."""

    advisories: tuple[Advisory, ...]
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Signal:
    kind: SignalKind
    country: str
    source: SourceId | None  # None для составных сигналов (consensus_up)
    strength: Strength
    evidence: str  # короткая цитата-основание
    url: str
    detected_at: datetime
    before: int | None = None  # уровень до (для сигналов смены уровня)
    after: int | None = None
    # Прежняя выдержка для «смены формулировки»; пусто, если её не сохраняли
    previous: str = ""

    def __post_init__(self) -> None:
        if not _ISO_ALPHA2_RE.match(self.country):
            raise ValueError(f"country должен быть ISO alpha-2: {self.country!r}")
        _check_aware(self.detected_at, "detected_at")
