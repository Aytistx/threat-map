from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime

from threatmap import feeds

STRINGS = {
    "level_1": "Increased caution",
    "level_2": "Essential travel only",
    "src_us": "U.S. Department of State",
    "chg_level_up": "{src} raised the level: {before} → {after}",
    "chg_wording_changed": "{src} changed the wording of its advice",
    "open_source": "Open the official page",
    "source_level": "Their level",
    "signal_note": "Detected automatically.",
}
BUILT = datetime(2026, 12, 5, tzinfo=UTC)


def _change(**kw: object) -> dict[str, object]:
    base: dict[str, object] = {
        "kind": "level_up",
        "country": "TR",
        "src": "us",
        "before": 1,
        "after": 2,
        "evidence": "Level 3",
        "url": "https://travel.state.gov/x",
        "at": "2026-12-04T10:00:00+00:00",
    }
    base.update(kw)
    return base


def _render(changes: list[dict[str, object]]) -> ET.Element:
    xml = feeds.rss(
        changes,
        title="T & S",
        description="d",
        site_url="https://example.org/",
        self_url="https://example.org/data/feed.xml",
        built_at=BUILT,
        strings=STRINGS,
        names={"TR": "Turkey"},
    )
    return ET.fromstring(xml)  # заодно проверка, что XML корректный (экранирование «&»)


def test_level_change_item() -> None:
    root = _render([_change()])
    item = root.find("channel/item")
    assert item is not None
    assert item.findtext("title") == (
        "Turkey: U.S. Department of State raised the level: "
        "Increased caution → Essential travel only"
    )
    assert item.findtext("link") == "https://example.org/#country=TR"
    assert "https://travel.state.gov/x" in (item.findtext("description") or "")
    assert item.findtext("pubDate") == "Fri, 04 Dec 2026 10:00:00 +0000"


def test_wording_change_has_before_and_now() -> None:
    root = _render([_change(kind="wording_changed", evidence="New <b>", previous="Old")])
    desc = root.findtext("channel/item/description") or ""
    assert "Before: «Old»" in desc and "Now: «New <b>»" in desc


def test_guid_is_stable_and_unique() -> None:
    a, b = _render([_change()]), _render([_change()])
    assert a.findtext("channel/item/guid") == b.findtext("channel/item/guid")
    c = _render([_change(at="2026-12-04T11:00:00+00:00")])
    assert c.findtext("channel/item/guid") != a.findtext("channel/item/guid")


def test_empty_feed_is_valid() -> None:
    root = _render([])
    assert root.find("channel/item") is None
    assert root.findtext("channel/title") == "T & S"


def test_unknown_country_falls_back_to_code() -> None:
    root = _render([_change(country="XK")])
    assert (root.findtext("channel/item/title") or "").startswith("XK: ")


def test_by_country_limit_and_order() -> None:
    items = [_change(at=f"2026-12-0{i}T00:00:00+00:00") for i in range(1, 4)]
    grouped = feeds.by_country(items)
    assert [c["at"] for c in grouped["TR"]] == [c["at"] for c in items]
    many = [_change() for _ in range(feeds.COUNTRY_FEED_LIMIT + 5)]
    assert len(feeds.by_country(many)["TR"]) == feeds.COUNTRY_FEED_LIMIT


def test_country_names_prefers_first_and_overrides() -> None:
    names = feeds.country_names(
        {"Korea": "KR", "South Korea": "KR", "Turkey": "TR", "Türkiye": "TR"}
    )
    assert names["TR"] == "Turkey" and names["KR"] == "South Korea"
