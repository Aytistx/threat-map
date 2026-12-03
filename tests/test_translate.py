from __future__ import annotations

from threatmap.core.models import LevelReading
from threatmap.output import advisory_to_dict
from threatmap.translate import cache_key, route, translate_excerpts, translate_one

from .test_merge_view import adv


def fake(text: str, src: str, dst: str) -> str:
    return f"[{src}>{dst}]{text}"


def test_route() -> None:
    assert route("en", "en") == []
    assert route("en", "ru") == [("en", "ru")]
    assert route("de", "uk") == [("de", "en"), ("en", "uk")]


def test_translate_one_uses_and_fills_cache() -> None:
    cache: dict[str, str] = {}
    assert translate_one("Hallo", "de", "ru", fake, cache) == "[en>ru][de>en]Hallo"
    assert len(cache) == 2
    # Второй вызов не трогает переводчик
    calls: list[str] = []
    translate_one("Hallo", "de", "ru", lambda t, a, b: calls.append(t) or t, cache)
    assert calls == []
    assert cache_key("x", "en", "ru") != cache_key("x", "en", "uk")


def test_translate_excerpts_skips_source_language_and_empty() -> None:
    items = [
        adv("us", "MX", LevelReading(1), excerpt="Exercise caution"),
        adv("de", "MX", LevelReading(0), excerpt="Vorsicht"),
        adv("ca", "MX", LevelReading(1), excerpt=""),
    ]
    result = translate_excerpts(items, fake, {})
    assert set(result[("us", "MX")]) == {"ru", "uk"}
    assert set(result[("de", "MX")]) == {"en", "ru", "uk"}
    assert ("ca", "MX") not in result


def test_output_includes_translations() -> None:
    a = adv("us", "MX", LevelReading(1), excerpt="Exercise caution")
    d = advisory_to_dict(a, {("us", "MX"): {"ru": "Осторожно"}})
    assert d["excerpt"] == "Exercise caution"
    assert d["excerpt_tr"] == {"ru": "Осторожно"}
    assert advisory_to_dict(a)["excerpt_tr"] == {}
