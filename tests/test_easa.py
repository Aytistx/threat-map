from __future__ import annotations

from typing import Any

import pytest

from threatmap.adapters import easa
from threatmap.core.changes import detect, snapshot
from threatmap.core.models import LevelReading as R
from threatmap.core.models import SignalKind
from threatmap.output import countries_doc

from .conftest import NOW, load
from .test_merge_view import adv


def _parse(cfg: dict[str, Any]) -> dict[str, Any]:
    result = easa.parse(
        load("easa/export.json"), name_to_iso2=cfg["easa_name_to_iso2"], fetched_at=NOW
    )
    assert result.errors == ()
    return {a.country: a for a in result.advisories}


def test_easa_only_active_bulletins(countries_cfg: dict[str, Any]) -> None:
    by = _parse(countries_cfg)
    # Бюллетень по Персидскому заливу раскладывается на пять стран
    assert {"BH", "KW", "QA", "OM", "AE"} <= set(by)
    assert {"UA", "RU", "IR", "SY"} <= set(by)
    # Израиль, Египет, Эфиопия — только в снятых бюллетенях
    assert not {"IL", "EG", "ET"} & set(by)
    assert by["UA"].reading == R(None)
    assert by["UA"].url.startswith("https://www.easa.europa.eu/en/node/")
    assert by["UA"].published_at is not None


@pytest.mark.parametrize("raw", [{}, {"conflict_zones": []}, None])
def test_easa_broken_response_raises(raw: Any) -> None:
    with pytest.raises(ValueError):
        easa.parse(raw, name_to_iso2={}, fetched_at=NOW)


def test_easa_unknown_country_is_error() -> None:
    raw = {"conflict_zones": [{"status": "Active", "name": "X", "country": "Atlantis", "Nid": "1"}]}
    result = easa.parse(raw, name_to_iso2={}, fetched_at=NOW)
    assert result.advisories == () and len(result.errors) == 1


def test_airspace_signal_on_new_bulletin_only() -> None:
    base = [adv("us", "IL", R(2)), adv("easa", "UA", R(None))]
    prev = snapshot(base, {})
    now_items = [*base, adv("easa", "IL", R(None))]
    [sig] = detect(prev, now_items, {}, at=NOW)
    assert sig.kind is SignalKind.AIRSPACE and sig.country == "IL"
    # Без прошлых данных EASA (первый запуск слоя) — тишина
    assert detect(snapshot([adv("us", "IL", R(2))], {}), now_items, {}, at=NOW) == []


def test_airspace_in_country_doc() -> None:
    from threatmap.core.view import build_views

    views = build_views([adv("us", "UA", R(3)), adv("uk", "UA", R(3))])
    doc = countries_doc(views, built_at=NOW, airspace=[adv("easa", "UA", R(None))])
    assert doc["countries"]["UA"]["airspace"]["url"].startswith("https://")
    assert all(s["src"] != "easa" for s in doc["countries"]["UA"]["sources"])
