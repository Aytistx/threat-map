"""Готовит site/data/world.geojson из Natural Earth 1:50m (запускается один раз, вручную).

Оставляем только код страны, округляем координаты до 0.01° (~1 км) и
выкидываем повторы точек: файл ужимается в разы, для карты мира точности хватает.
У Франции, Норвегии и Косово ISO_A2 = -99, поэтому берём ISO_A2_EH.

python scripts/prepare_geo.py ne_50m_admin_0_countries.geojson site/data/world.geojson
python scripts/prepare_geo.py --fix site/data/world.geojson   # только перенос Крыма в готовом файле
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

PRECISION = 2
# Непризнанные образования красим как страну, частью которой их считают МИДы
NAME_FALLBACK = {"Somaliland": "SO", "Turkish Republic of Northern Cyprus": "CY"}

# Крым: Natural Earth по умолчанию рисует границы «де-факто», и полуостров попадает в Россию.
# Все МИДы в источниках считают Крым частью Украины и пишут о нём на странице Украины,
# поэтому полигон, целиком лежащий в этой рамке, переносим из RU в UA
CRIMEA_BBOX = (32.3, 44.3, 36.8, 46.3)  # lon_min, lat_min, lon_max, lat_max

Ring = list[list[float]]


def _ring(coords: list[list[float]]) -> Ring | None:
    out: Ring = []
    for lon, lat, *_ in coords:
        point = [round(lon, PRECISION), round(lat, PRECISION)]
        if not out or out[-1] != point:
            out.append(point)
    # Кольцо из <4 точек после округления выродилось — для мелкого острова это норма
    return out if len(out) >= 4 else None


def _polygon(rings: list[list[list[float]]]) -> list[Ring] | None:
    outer = _ring(rings[0])
    if outer is None:
        return None
    holes = [r for r in (_ring(h) for h in rings[1:]) if r is not None]
    return [outer, *holes]


def _code(props: dict[str, Any]) -> str | None:
    for key in ("ISO_A2_EH", "ISO_A2", "WB_A2"):
        value = str(props.get(key, ""))
        if re.fullmatch(r"[A-Z]{2}", value):
            return value
    return NAME_FALLBACK.get(str(props.get("NAME_EN", "")))


def _inside_bbox(poly: list[Ring], bbox: tuple[float, float, float, float]) -> bool:
    lon_min, lat_min, lon_max, lat_max = bbox
    return all(lon_min <= lon <= lon_max and lat_min <= lat <= lat_max for lon, lat in poly[0])


def move_crimea(features: list[dict[str, Any]]) -> int:
    """Переносит полигоны Крыма из RU в UA (на месте). Возвращает, сколько перенесено."""
    by_iso = {f["properties"]["iso"]: f for f in features}
    ru, ua = by_iso.get("RU"), by_iso.get("UA")
    if ru is None or ua is None:
        return 0
    crimea = [p for p in ru["geometry"]["coordinates"] if _inside_bbox(p, CRIMEA_BBOX)]
    ru["geometry"]["coordinates"] = [
        p for p in ru["geometry"]["coordinates"] if not _inside_bbox(p, CRIMEA_BBOX)
    ]
    ua["geometry"]["coordinates"].extend(crimea)
    return len(crimea)


def main(src: Path, dst: Path) -> None:
    data = json.loads(src.read_text(encoding="utf-8"))
    features = []
    skipped = []
    for feat in data["features"]:
        props = feat["properties"]
        code = _code(props)
        geom = feat["geometry"]
        if code is None or geom is None:
            skipped.append(props.get("NAME_EN"))
            continue
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        kept = [p for p in (_polygon(poly) for poly in polys) if p is not None]
        if not kept:
            skipped.append(props.get("NAME_EN"))
            continue
        features.append(
            {
                "type": "Feature",
                "properties": {"iso": code},
                "geometry": {"type": "MultiPolygon", "coordinates": kept},
            }
        )
    moved = move_crimea(features)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )
    print(
        f"{len(features)} стран, пропущено: {skipped}, Крым → UA: {moved}, "
        f"{dst.stat().st_size // 1024} КБ"
    )


def fix_existing(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    moved = move_crimea(data["features"])
    path.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"Крым → UA: {moved}")


if __name__ == "__main__":
    if sys.argv[1] == "--fix":
        fix_existing(Path(sys.argv[2]))
    else:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
