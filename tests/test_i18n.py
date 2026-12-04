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
    assert set(data) == {"en", "es", "ru", "uk"}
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
        for lang in ("es", "ru", "uk"):
            assert set(re.findall(r"\{\w+\}", data[lang][key])) == expected, (lang, key)


def test_language_picker_matches_dictionary() -> None:
    # Язык в словаре без пункта в выпадающем списке (или наоборот) — тихая ошибка UI
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    app = (ROOT / "site" / "app.js").read_text(encoding="utf-8")
    lang_select = re.search(r'<select id="lang">(.*?)</select>', html, re.DOTALL)
    assert lang_select
    options = set(re.findall(r'<option value="(\w+)"', lang_select.group(1)))
    langs_match = re.search(r"var LANGS = \[([^\]]*)\]", app)
    assert langs_match
    langs = set(re.findall(r'"(\w+)"', langs_match.group(1)))
    assert options == langs == set(_load())


def test_data_i18n_keys_exist() -> None:
    # Ключ в разметке без строки в словаре показал бы пользователю сам ключ
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'data-i18n="(\w+)"', html))
    assert used <= set(_load()["en"]), used - set(_load()["en"])


def test_gdacs_codes_translated() -> None:
    from threatmap.adapters import gdacs

    en = _load()["en"]
    needed = {f"gdacs_type_{t}" for t in gdacs.EVENT_TYPES}
    needed |= {f"gdacs_alert_{a}" for a in gdacs.ALERT_LEVELS}
    assert needed <= set(en), needed - set(en)
