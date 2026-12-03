from __future__ import annotations

import re
from typing import Any


def test_iso_mapping_values_are_alpha2(countries_cfg: dict[str, Any]) -> None:
    for iso3, iso2 in countries_cfg["iso3_to_iso2"].items():
        assert re.fullmatch(r"[A-Z]{3}", iso3), iso3
        assert re.fullmatch(r"[A-Z]{2}", iso2), iso2


def test_overrides_are_alpha2_lists(countries_cfg: dict[str, Any]) -> None:
    for slug, codes in countries_cfg["us_link_overrides"].items():
        assert all(re.fullmatch(r"[A-Z]{2}", c) for c in codes), slug


def test_uk_slugs_map_to_alpha2(countries_cfg: dict[str, Any]) -> None:
    for slug, codes in countries_cfg["uk_slug_to_iso2"].items():
        assert codes and all(re.fullmatch(r"[A-Z]{2}", c) for c in codes), slug


def test_easa_names_map_to_alpha2(countries_cfg: dict[str, Any]) -> None:
    assert all(re.fullmatch(r"[A-Z]{2}", c) for c in countries_cfg["easa_name_to_iso2"].values())
