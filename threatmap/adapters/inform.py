"""INFORM Risk (JRC Еврокомиссии + межагентская группа ООН): риск гуманитарного кризиса.

Отдельный слой, в сводный балл МИДов не входит: это не совет «ехать или нет»,
а долгосрочная оценка опасностей, уязвимости и нехватки ресурсов страны.
Выходит дважды в год; лицензия CC BY 4.0 (указана в листе About самого файла).

API JRC с раннеров GitHub отвечает ошибками, поэтому берём официальный XLSX:
ссылку на свежий выпуск ищем на странице «Results and data».
"""

from __future__ import annotations

import io
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urljoin

PAGE_URL = "https://drmkc.jrc.ec.europa.eu/inform-index/INFORM-Risk/Results-and-data"
LICENSE = "CC BY 4.0"
# Меньше — значит сменился формат файла, а не мир
MIN_COUNTRIES = 150

# Файлы вида INFORM_Risk_2026_v072.xlsx, INFORM_Risk_Mid_2026_v073.xlsx;
# INFORM2026_TREND_... — многолетний архив, он не подходит
_XLSX_RE = re.compile(r'href="([^"]*/INFORM_Risk_(?:Mid_)?(\d{4})[^"/]*?_v(\d+)\.xlsx)"', re.I)

# Колонки листа «INFORM Risk ... (a-z)» по заголовку строки с ISO3
_COLUMNS = {
    "risk": "INFORM RISK",
    "risk_class": "RISK CLASS",
    "rank": "Rank",
    "hazard": "HAZARD & EXPOSURE",
    "vulnerability": "VULNERABILITY",
    "coping": "LACK OF COPING CAPACITY",
    "reliability": "Lack of Reliability (*)",
}
RISK_CLASSES = ("Very Low", "Low", "Medium", "High", "Very High")


@dataclass(frozen=True)
class InformScore:
    risk: float
    risk_class: str
    rank: int | None
    hazard: float | None
    vulnerability: float | None
    coping: float | None
    reliability: float | None


@dataclass(frozen=True)
class InformLayer:
    release: str
    url: str
    countries: dict[str, InformScore]
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "release": self.release,
            "url": self.url,
            "page": PAGE_URL,
            "license": LICENSE,
            "countries": {k: asdict(v) for k, v in sorted(self.countries.items())},
        }


def layer_from_dict(data: Any) -> InformLayer | None:
    """Обратная сборка из кэша в ветке data; битый кэш — как его отсутствие."""
    try:
        return InformLayer(
            release=str(data["release"]),
            url=str(data["url"]),
            countries={k: InformScore(**v) for k, v in data["countries"].items()},
        )
    except (KeyError, TypeError, AttributeError):
        return None


def latest_xlsx_url(page_html: str) -> str:
    """Свежайший выпуск: старше год, при равном годе — больше номер версии."""
    found = [
        (int(year), int(version), urljoin(PAGE_URL, href))
        for href, year, version in _XLSX_RE.findall(page_html)
        if "trend" not in href.lower()
    ]
    if not found:
        raise ValueError("INFORM: на странице нет ссылки на XLSX выпуска")
    return max(found)[2]


def _num(value: Any) -> float | None:
    # В файле пропуски бывают пустыми ячейками или «x»
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _release(wb: Any) -> str:
    if "About" not in wb.sheetnames:
        return ""
    rows = list(wb["About"].iter_rows(max_row=10, max_col=1, values_only=True))
    for i, (cell,) in enumerate(rows):
        if isinstance(cell, str) and cell.strip().lower() == "release:" and i + 1 < len(rows):
            return str(rows[i + 1][0] or "").strip()
    return ""


def parse_xlsx(data: bytes, *, iso3_to_iso2: Mapping[str, str], url: str) -> InformLayer:
    import openpyxl  # type: ignore[import-untyped,unused-ignore]

    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheet = next((n for n in wb.sheetnames if n.startswith("INFORM Risk") and "(a-z)" in n), None)
    if sheet is None:
        raise ValueError(f"INFORM: нет листа с баллами, листы: {wb.sheetnames}")
    rows = list(wb[sheet].iter_rows(values_only=True))
    header_idx = next((i for i, r in enumerate(rows) if len(r) > 1 and r[1] == "ISO3"), None)
    if header_idx is None:
        raise ValueError("INFORM: не найдена строка заголовков с ISO3")
    header = rows[header_idx]
    col: dict[str, int] = {}
    for key, title in _COLUMNS.items():
        if title not in header:
            raise ValueError(f"INFORM: нет колонки {title!r}")
        col[key] = header.index(title)

    countries: dict[str, InformScore] = {}
    errors: list[str] = []
    for row in rows[header_idx + 1 :]:
        iso3 = row[1] if len(row) > 1 else None
        if not isinstance(iso3, str) or len(iso3) != 3:
            continue
        risk = _num(row[col["risk"]])
        risk_class = row[col["risk_class"]]
        # Непонятный балл — пропуск страны, а не «низкий риск»
        if risk is None or risk_class not in RISK_CLASSES:
            errors.append(f"{iso3}: нет балла или класса риска")
            continue
        iso2 = iso3_to_iso2.get(iso3)
        if iso2 is None:
            errors.append(f"{iso3}: нет в iso3_to_iso2")
            continue
        rank = _num(row[col["rank"]])
        countries[iso2] = InformScore(
            risk=risk,
            risk_class=str(risk_class),
            rank=int(rank) if rank is not None else None,
            hazard=_num(row[col["hazard"]]),
            vulnerability=_num(row[col["vulnerability"]]),
            coping=_num(row[col["coping"]]),
            reliability=_num(row[col["reliability"]]),
        )
    if len(countries) < MIN_COUNTRIES:
        raise ValueError(f"INFORM: слишком мало стран: {len(countries)}")
    return InformLayer(release=_release(wb), url=url, countries=countries, errors=tuple(errors))
