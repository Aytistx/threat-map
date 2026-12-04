from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from threatmap.core.models import LevelReading, Signal, SignalKind, Strength
from threatmap.output import advisory_to_dict, feed_doc, published_signals, recent_by_country
from threatmap.translate import (
    cache_key,
    route,
    translate_evidence,
    translate_excerpts,
    translate_many,
)

from .conftest import NOW
from .test_merge_view import adv

CALLS: list[tuple[int, str, str]] = []


def fake(texts: Sequence[str], src: str, dst: str) -> list[str]:
    CALLS.append((len(texts), src, dst))
    return [f"[{src}>{dst}]{t}" for t in texts]


def test_route() -> None:
    assert route("en", "en") == []
    assert route("en", "ru") == [("en", "ru")]
    assert route("de", "uk") == [("de", "en"), ("en", "uk")]
    # Испанский из немецкого — напрямую, без английского посредника
    assert route("de", "es") == [("de", "es")]
    assert route("en", "es") == [("en", "es")]


def test_translate_many_batches_pivots_and_caches() -> None:
    CALLS.clear()
    cache: dict[str, str] = {}
    reqs = [("Hallo", "de", "ru"), ("Hallo", "de", "uk"), ("Hi", "en", "ru")]
    done = translate_many(reqs, fake, cache)
    assert done[("Hallo", "de", "ru")] == "[en>ru][de>en]Hallo"
    assert done[("Hi", "en", "ru")] == "[en>ru]Hi"
    # de→en один раз на оба целевых языка; en→ru одной пачкой для двух текстов
    assert (1, "de", "en") in CALLS and (2, "en", "ru") in CALLS
    CALLS.clear()
    translate_many(reqs, fake, cache)
    assert CALLS == []  # всё из кэша
    assert cache_key("x", "en", "ru") != cache_key("x", "en", "uk")


def test_translate_excerpts_skips_source_language_and_empty() -> None:
    items = [
        adv("us", "MX", LevelReading(1), excerpt="Exercise caution"),
        adv("de", "MX", LevelReading(0), excerpt="Vorsicht"),
        adv("ca", "MX", LevelReading(1), excerpt=""),
    ]
    result = translate_excerpts(items, fake, {})
    assert set(result[("us", "MX")]) == {"es", "ru", "uk"}
    assert set(result[("de", "MX")]) == {"en", "es", "ru", "uk"}
    assert result[("de", "MX")]["es"] == "[de>es]Vorsicht"
    assert ("ca", "MX") not in result


def test_output_includes_translations() -> None:
    a = adv("us", "MX", LevelReading(1), excerpt="Exercise caution")
    d = advisory_to_dict(a, {("us", "MX"): {"ru": "Осторожно"}})
    assert d["excerpt"] == "Exercise caution"
    assert d["excerpt_tr"] == {"ru": "Осторожно"}
    assert advisory_to_dict(a)["excerpt_tr"] == {}


def test_budget_limits_new_translations_and_drops_rest() -> None:
    cache: dict[str, str] = {}
    reqs = [(f"t{i}", "en", "ru") for i in range(5)]
    done = translate_many(reqs, fake, cache, budget=2)
    assert len(done) == 2 and len(cache) == 2
    # Следующий запуск добирает остаток
    done = translate_many(reqs, fake, cache, budget=10)
    assert len(done) == 5


def test_budget_is_shared_between_languages() -> None:
    reqs = [(f"t{i}", "en", lang) for i in range(10) for lang in ("ru", "uk")]
    done = translate_many(reqs, fake, {}, budget=6)
    assert sum(1 for r in done if r[2] == "uk") == 3
    assert sum(1 for r in done if r[2] == "ru") == 3


def test_broken_pair_does_not_drop_other_languages() -> None:
    def flaky(texts: Sequence[str], src: str, dst: str) -> list[str]:
        if dst == "es":
            raise OSError("модель не найдена")
        return [f"[{src}>{dst}]{t}" for t in texts]

    cache: dict[str, str] = {}
    done = translate_many([("Hi", "en", "es"), ("Hi", "en", "ru")], flaky, cache)
    assert done == {("Hi", "en", "ru"): "[en>ru]Hi"}


def _sig(kind: str, src: str | None, evidence: str, days_ago: int = 0) -> Signal:
    return Signal(
        kind=SignalKind(kind),
        country="UA",
        source=src,  # type: ignore[arg-type]
        strength=Strength.HIGH,
        evidence=evidence,
        url="https://example.org",
        detected_at=NOW - timedelta(days=days_ago),
    )


def test_evidence_translated_from_source_language() -> None:
    sigs = [
        _sig("leave_now", "us", "Depart immediately"),
        _sig("staff_departure", "de", "Ausreise empfohlen"),
    ]
    out = translate_evidence(sigs, fake, {}, budget=100)
    assert set(out["Depart immediately"]) == {"es", "ru", "uk"}
    assert out["Ausreise empfohlen"]["es"] == "[de>es]Ausreise empfohlen"
    assert out["Ausreise empfohlen"]["en"] == "[de>en]Ausreise empfohlen"


def test_published_signals_skip_hidden_and_empty_evidence() -> None:
    sigs = [
        _sig("level_up", "us", "Level 4"),  # цитата в UI не показывается
        _sig("consensus_up", None, ""),
        _sig("leave_now", "uk", "Leave now", days_ago=2),
    ]
    assert [s.evidence for s in published_signals(sigs, now=NOW)] == ["Leave now"]


def test_feed_carries_evidence_translation() -> None:
    sig = _sig("leave_now", "us", "Depart immediately")
    doc = feed_doc([sig], built_at=NOW, evidence_tr={"Depart immediately": {"ru": "Уезжайте"}})
    assert doc["changes"][0]["evidence_tr"] == {"ru": "Уезжайте"}
    recent = recent_by_country([sig], now=NOW)
    assert recent["UA"][0]["evidence_tr"] == {}
