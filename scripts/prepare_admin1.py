"""Готовит границы провинций для карты районов: site/data/admin1/XX.geojson (разово, вручную).

Источник — Natural Earth 1:10m admin-1 (общественное достояние). Оставляем код ISO 3166-2
и названия на языках интерфейса; упрощаем mapshaper (общая топология — без щелей между
соседними провинциями), мелкие острова возвращаем из оригинала (scripts/simplify_geo.py):
у Трата остров Ко Чанг — сам по себе район из предупреждения Австрии.

    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/
        geojson/ne_10m_admin_1_states_provinces.geojson   (одной строкой)
    python scripts/prepare_admin1.py ne_10m_admin_1_states_provinces.geojson \
        site/data/admin1 TR EG TH MX IN

Нужен npx (Node): mapshaper запускается через него.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from simplify_geo import restore_islands

KEEP_PERCENT = "10%"
LANGS = ("en", "es", "ru", "uk")


def _feature(f: dict[str, Any]) -> dict[str, Any]:
    p = f["properties"]
    return {
        "type": "Feature",
        "properties": {
            "code": p["iso_3166_2"],
            "name": {
                lang: p.get(f"name_{lang}") or p.get("name_en") or p["name"] for lang in LANGS
            },
        },
        "geometry": f["geometry"],
    }


def main(src: Path, out_dir: Path, countries: list[str]) -> None:
    data = json.loads(src.read_text(encoding="utf-8"))
    # Код вида «MX-X01~» — служебные объекты Natural Earth без провинции ISO
    picked = [
        _feature(f)
        for f in data["features"]
        if f["properties"].get("iso_a2") in countries
        and "~" not in str(f["properties"].get("iso_3166_2"))
        and f["geometry"] is not None
    ]
    original = {"type": "FeatureCollection", "features": picked}
    with tempfile.TemporaryDirectory() as tmp:
        raw, simple = Path(tmp) / "raw.geojson", Path(tmp) / "simple.geojson"
        raw.write_text(json.dumps(original), encoding="utf-8")
        subprocess.run(
            ["npx", "--yes", "mapshaper@0.6", str(raw), "-simplify", KEEP_PERCENT, "keep-shapes",
             "planar", "-o", "precision=0.01", "format=geojson", str(simple)],
            check=True,
        )  # fmt: skip
        simplified = json.loads(simple.read_text(encoding="utf-8"))
    restore_islands(original, simplified)
    out_dir.mkdir(parents=True, exist_ok=True)
    for iso in countries:
        features = [
            {"type": "Feature", "properties": f["properties"], "geometry": f["geometry"]}
            for f in simplified["features"]
            if f["properties"]["code"].startswith(iso + "-")
        ]
        path = out_dir / f"{iso}.geojson"
        path.write_text(
            json.dumps(
                {"type": "FeatureCollection", "features": features},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            encoding="utf-8",
        )
        print(f"{iso}: {len(features)} провинций, {path.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:])
