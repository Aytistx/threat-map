"""Карта стран: Крым должен открываться как Украина (так его считают все МИДы в источниках)."""

from __future__ import annotations

import importlib.util
import json
from typing import Any

from .conftest import ROOT

_spec = importlib.util.spec_from_file_location("prepare_geo", ROOT / "scripts" / "prepare_geo.py")
assert _spec and _spec.loader
prepare_geo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prepare_geo)


def _inside(pt: tuple[float, float], ring: list[list[float]]) -> bool:
    x, y = pt
    inside = False
    for i in range(len(ring)):
        (x1, y1), (x2, y2) = ring[i], ring[i - 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _country_at(features: list[dict[str, Any]], pt: tuple[float, float]) -> str | None:
    for f in features:
        for poly in f["geometry"]["coordinates"]:
            if _inside(pt, poly[0]):
                return str(f["properties"]["iso"])
    return None


def test_crimea_is_ukraine_in_world_geojson() -> None:
    features = json.loads((ROOT / "site" / "data" / "world.geojson").read_text())["features"]
    assert _country_at(features, (34.1, 45.0)) == "UA"  # центр полуострова
    assert _country_at(features, (33.52, 44.6)) == "UA"  # Севастополь
    assert _country_at(features, (37.6, 55.75)) == "RU"  # Москва
    assert _country_at(features, (39.7, 47.2)) == "RU"  # Ростов-на-Дону — за рамкой


def test_move_crimea_is_idempotent_and_only_moves_bbox() -> None:
    square = [[[33.0, 45.0], [34.0, 45.0], [34.0, 46.0], [33.0, 45.0]]]
    moscow = [[[37.0, 55.0], [38.0, 55.0], [38.0, 56.0], [37.0, 55.0]]]
    feats: list[dict[str, Any]] = [
        {"properties": {"iso": "RU"}, "geometry": {"coordinates": [square, moscow]}},
        {"properties": {"iso": "UA"}, "geometry": {"coordinates": []}},
    ]
    assert prepare_geo.move_crimea(feats) == 1
    assert feats[0]["geometry"]["coordinates"] == [moscow]
    assert feats[1]["geometry"]["coordinates"] == [square]
    assert prepare_geo.move_crimea(feats) == 0
