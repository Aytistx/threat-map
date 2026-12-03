"""Урезает полные ответы источников (ветка fixtures) до набора стран для тестов.

Полные ответы весят мегабайты; в репозиторий кладём реальные записи, но
только те, что покрывают обычные и граничные случаи.

Запуск: python scripts/trim_fixtures.py <папка fx из ветки fixtures>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

US_KEEP = (
    "destination.mex.",
    "destination.ukr.",
    "destination.xgz.",
    "destination.xwb.",
    "destination.xks.",
    "destination.deu.",
    "destination.isr.",
    "destination.rus.",
    "destination.atg.",
    "tonga-travel-advisory",
    "french-west-indies-travel-advisory",
)
DE_KEEP = {"UA", "RU", "IL", "MX", "TG", "LY", "NG", "FR", "XK", "PS"}
CA_KEEP = {"UA", "RU", "IL", "MX", "TG", "FR", "AF", "DZ", "BH", "PT-20", "IC", "XK"}


def _dump(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(src: Path) -> None:
    us = json.loads((src / "us" / "travel_advisories.json").read_text(encoding="utf-8"))
    _dump(OUT / "us" / "advisories.json", [e for e in us if any(k in e["Link"] for k in US_KEEP)])

    de = json.loads((src / "de" / "travelwarning.json").read_text(encoding="utf-8"))["response"]
    ids = [i for i in de["contentList"] if de[i]["countryCode"] in DE_KEEP]
    trimmed = {"lastModified": de["lastModified"], "contentList": ids} | {i: de[i] for i in ids}
    _dump(OUT / "de" / "travelwarning.json", {"response": trimmed})

    ca = json.loads((src / "ca" / "index-updated.json").read_text(encoding="utf-8"))
    data = {k: v for k, v in ca["data"].items() if k in CA_KEEP}
    _dump(OUT / "ca" / "index-updated.json", {"metadata": ca["metadata"], "data": data})


if __name__ == "__main__":
    main(Path(sys.argv[1]))
