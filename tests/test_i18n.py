from __future__ import annotations

import json
import re

from threatmap.core.reasons import REASON_TAGS
from threatmap.core.view import SCORED_SOURCES

from .conftest import ROOT


def _load() -> dict[str, dict[str, str]]:
    src = (ROOT / "site" / "i18n.js").read_text(encoding="utf-8")
    match = re.search(r"window\.I18N\s*=\s*(\{.*\});\s*$", src, re.DOTALL)
    assert match, "i18n.js должен содержать window.I18N = {...};"
    data: dict[str, dict[str, str]] = json.loads(match.group(1))
    return data


def test_all_languages_have_same_keys() -> None:
    data = _load()
    assert set(data) == {"en", "ru", "uk"}
    keys = set(data["en"])
    for lang, strings in data.items():
        assert set(strings) == keys, f"{lang}: {set(strings) ^ keys}"
        assert all(v.strip() for v in strings.values()), lang


def test_codes_from_backend_are_translated() -> None:
    en = _load()["en"]
    needed = {f"tag_{t}" for t in REASON_TAGS} | {f"src_{s}" for s in SCORED_SOURCES}
    needed |= {f"level_{lvl}" for lvl in range(4)}
    assert needed <= set(en), needed - set(en)


def test_placeholders_match_across_languages() -> None:
    data = _load()
    for key, value in data["en"].items():
        expected = set(re.findall(r"\{\w+\}", value))
        for lang in ("ru", "uk"):
            assert set(re.findall(r"\{\w+\}", data[lang][key])) == expected, (lang, key)
