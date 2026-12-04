from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import threatmap.run as run
from threatmap.adapters import inform

from .conftest import FIXTURES

XLSX = FIXTURES / "inform" / "inform_risk_mid_2026_trimmed.xlsx"


@pytest.fixture(scope="module")
def layer(countries_cfg: dict[str, Any]) -> inform.InformLayer:
    return inform.parse_xlsx(
        XLSX.read_bytes(), iso3_to_iso2=countries_cfg["iso3_to_iso2"], url="https://x/a.xlsx"
    )


def test_latest_xlsx_skips_trend_and_takes_newest_version() -> None:
    page = (FIXTURES / "inform" / "results_links.html").read_text(encoding="utf-8")
    assert inform.latest_xlsx_url(page) == (
        "https://drmkc.jrc.ec.europa.eu/inform-index/Portals/0/InfoRM/2026/"
        "INFORM_Risk_Mid_2026_v073.xlsx"
    )


def test_latest_xlsx_without_links_is_an_error() -> None:
    with pytest.raises(ValueError):
        inform.latest_xlsx_url("<html></html>")


def test_parse_real_release(layer: inform.InformLayer) -> None:
    assert layer.release == "1 September 2026 v 0.7.3"
    assert len(layer.countries) >= 190 and not layer.errors
    ua = layer.countries["UA"]
    assert (ua.risk, ua.risk_class, ua.rank) == (5.7, "High", 37)
    assert (ua.hazard, ua.vulnerability, ua.coping) == (8.1, 6.1, 3.8)
    assert {s.risk_class for s in layer.countries.values()} <= set(inform.RISK_CLASSES)


def test_unknown_iso3_goes_to_errors_not_silently_dropped(countries_cfg: dict[str, Any]) -> None:
    cfg = {k: v for k, v in countries_cfg["iso3_to_iso2"].items() if k != "UKR"}
    result = inform.parse_xlsx(XLSX.read_bytes(), iso3_to_iso2=cfg, url="u")
    assert "UA" not in result.countries
    assert any(e.startswith("UKR") for e in result.errors)


def test_too_few_countries_is_a_format_error() -> None:
    with pytest.raises(ValueError):
        inform.parse_xlsx(XLSX.read_bytes(), iso3_to_iso2={"UKR": "UA"}, url="u")


def test_roundtrip_through_cache(layer: inform.InformLayer) -> None:
    restored = inform.layer_from_dict(json.loads(json.dumps(layer.to_dict())))
    assert restored is not None and restored.countries == layer.countries
    assert inform.layer_from_dict({"release": "x"}) is None


def test_run_falls_back_to_cached_release(
    tmp_path: Path, layer: inform.InformLayer, countries_cfg: dict[str, Any]
) -> None:
    # Сеть недоступна (conftest) — берём выпуск, сохранённый в ветке data
    (tmp_path / run.INFORM_CACHE).write_text(json.dumps(layer.to_dict()), encoding="utf-8")
    got = run._inform(tmp_path, countries_cfg)
    assert got is not None and got.countries["UA"].risk == 5.7
    assert run._inform(None, countries_cfg) is None


def test_run_reuses_cache_when_url_unchanged(
    tmp_path: Path,
    layer: inform.InformLayer,
    countries_cfg: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def same(cached: inform.InformLayer | None, cfg: dict[str, Any]) -> Any:
        assert cached is not None
        return cached

    monkeypatch.setattr(run, "_collect_inform", same)
    path = tmp_path / run.INFORM_CACHE
    path.write_text(json.dumps(layer.to_dict()), encoding="utf-8")
    before = path.stat().st_mtime_ns
    assert run._inform(tmp_path, countries_cfg) is not None
    assert path.stat().st_mtime_ns == before
