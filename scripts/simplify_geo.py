"""Упрощает site/data/world.geojson для быстрой загрузки (запускается вручную, разово).

Шаг 1 — mapshaper (npm): упрощение с общей топологией, чтобы между соседями не появлялись
щели и наложения. Независимое упрощение каждой страны (Дуглас — Пекер по полигонам) этого
не гарантирует.

    npx mapshaper@0.6 site/data/world.geojson -simplify 35% keep-shapes planar \\
        -o precision=0.01 format=geojson /tmp/s35.geojson

Шаг 2 — этот скрипт: mapshaper при упрощении выбрасывает мелкие острова (keep-shapes
оставляет у страны только один полигон) — у Кирибати из 19 полигонов остаётся 1, у Греции
пропадают острова Эгейского моря. Острова не граничат с соседями, поэтому их можно вернуть
из исходного файла без вреда для топологии.

    python scripts/simplify_geo.py site/data/world.geojson /tmp/s35.geojson site/data/world.geojson

8 дек 2026: 1,47 МБ → 0,63 МБ (gzip 430 → 202 КБ); полигонов 1619 → 1607 — потерялись
несколько островков у соседних крупных островов (Филиппины, Соломоновы острова, Фиджи).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Острова меньше ~1 кв. градуса возвращаем из оригинала; крупные mapshaper не теряет
SMALL_AREA = 1.0

Ring = list[list[float]]
Polygon = list[Ring]


def polygons(feature: dict[str, Any]) -> list[Polygon]:
    geom = feature["geometry"]
    coords: list[Polygon] = (
        geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    )
    return coords


def area_centroid(ring: Ring) -> tuple[float, tuple[float, float]]:
    """Площадь (в кв. градусах) и центр тяжести кольца по формуле шнурования."""
    a = cx = cy = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1], strict=True):
        c = x0 * y1 - x1 * y0
        a += c
        cx += (x0 + x1) * c
        cy += (y0 + y1) * c
    if abs(a) < 1e-12:
        return 0.0, (ring[0][0], ring[0][1])
    return abs(a) / 2, (cx / (3 * a), cy / (3 * a))


def inside(point: tuple[float, float], ring: Ring) -> bool:
    x, y = point
    hit = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def bbox(ring: Ring) -> tuple[float, float, float, float]:
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return min(xs), min(ys), max(xs), max(ys)


def restore_islands(original: dict[str, Any], simplified: dict[str, Any]) -> int:
    """Возвращает в simplified мелкие полигоны, потерянные при упрощении. Меняет на месте."""
    # По порядку, а не по коду: у Сомали, Кипра и Австралии по два объекта с одним кодом
    # (Сомалиленд, Северный Кипр, острова), mapshaper порядок объектов сохраняет
    restored = 0
    for feat, target in zip(original["features"], simplified["features"], strict=True):
        kept = polygons(target)
        base = list(kept)
        # Остров, который mapshaper упростил, а не выбросил, мог сместить центр за свой
        # контур — сверяем ещё и с рамками мелких полигонов, иначе он задвоится
        boxes = [bbox(p[0]) for p in base if area_centroid(p[0])[0] < SMALL_AREA]
        for poly in polygons(feat):
            area, (cx, cy) = area_centroid(poly[0])
            if area >= SMALL_AREA or any(inside((cx, cy), p[0]) for p in base):
                continue
            if any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes):
                continue
            kept.append(poly)
            restored += 1
        target["geometry"] = {"type": "MultiPolygon", "coordinates": kept}
    return restored


def main(src: Path, simplified_path: Path, dst: Path) -> None:
    original = json.loads(src.read_text(encoding="utf-8"))
    simplified = json.loads(simplified_path.read_text(encoding="utf-8"))
    if [f["properties"]["iso"] for f in original["features"]] != [
        f["properties"]["iso"] for f in simplified["features"]
    ]:
        raise SystemExit("после mapshaper набор стран изменился — проверьте команду")
    restored = restore_islands(original, simplified)
    # Только код страны: mapshaper мог добавить свои поля
    features = [
        {
            "type": "Feature",
            "properties": {"iso": f["properties"]["iso"]},
            "geometry": f["geometry"],
        }
        for f in simplified["features"]
    ]
    dst.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )
    total = sum(len(f["geometry"]["coordinates"]) for f in features)
    print(f"возвращено островов: {restored}, полигонов: {total}, {dst.stat().st_size // 1024} КБ")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
