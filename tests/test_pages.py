from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from threatmap import notify, pages, run

STRINGS = notify.ui_strings()
BUILT = "2026-12-06T03:00:00+00:00"

DETAIL: dict[str, Any] = {
    "sources": [
        {
            "src": "us",
            "state": "risks",
            "level": 2,
            "raw": "Level 3: Reconsider Travel",
            "excerpt": "Reconsider travel due to <terrorism>.",
            "excerpt_tr": {"ru": "Пересмотрите поездку из-за терроризма."},
            "regions": [
                {"level": 3, "text": "Do not travel to Hakkari", "tr": {"ru": "Не ехать в Хаккари"}}
            ],
            "url": "https://travel.state.gov/tr",
            "updated": "2026-12-01T10:00:00+00:00",
        }
    ],
    "missing": [
        {"src": "de", "state": "not_covered"},
        {"src": "jp", "state": "not_covered"},
        {"src": "uk", "state": "stale"},
    ],
    "changes": [
        {
            "kind": "level_up",
            "src": "us",
            "before": 1,
            "after": 2,
            "at": "2026-12-05T00:00:00+00:00",
        }
    ],
}


def test_slugs_are_ascii_unique_and_stable() -> None:
    s = pages.slugs(["TR", "CI", "US", "XK"])
    assert s["TR"] == "turkiye"
    assert s["CI"] == "cote-divoire"
    assert all(re.fullmatch(r"[a-z0-9-]+", v) for v in s.values())
    assert len(set(s.values())) == 4


def test_country_names_follow_cldr() -> None:
    assert pages.country_names(["TR"], "ru") == {"TR": "Турция"}
    assert pages.country_names(["TR"], "uk") == {"TR": "Туреччина"}


def test_country_page_content_and_seo_tags() -> None:
    slug_map = pages.slugs(["TR"])
    html = pages.country_page(
        "TR",
        lang="ru",
        name="Турция",
        detail=DETAIL,
        summary={"consensus": 2, "max": 3},
        strings=STRINGS["ru"],
        site_url="https://x.test/",
        slug_map=slug_map,
        built_at=BUILT,
    )
    assert '<html lang="ru">' in html
    assert "<title>Турция: безопасно ли туда ехать? Что говорят МИДы</title>" in html
    assert '<link rel="canonical" href="https://x.test/ru/turkiye.html">' in html
    for lang in ("en", "es", "uk", "x-default"):
        assert f'hreflang="{lang}"' in html
    assert "Пересмотрите поездку из-за терроризма." in html  # перевод на язык страницы
    assert "Не ехать в Хаккари" in html
    assert "https://travel.state.gov/tr" in html
    assert "../#country=TR" in html and "startapp=TR_seo" in html
    assert STRINGS["ru"]["src_short_de"] + ", " + STRINGS["ru"]["src_short_jp"] in html
    assert STRINGS["ru"]["heuristic_note"] in html  # сводный уровень подписан как эвристика


def test_english_page_escapes_original_excerpt() -> None:
    html = pages.country_page(
        "TR",
        lang="en",
        name="Türkiye",
        detail=DETAIL,
        summary={"consensus": 2, "max": 2},
        strings=STRINGS["en"],
        site_url="https://x.test/",
        slug_map=pages.slugs(["TR"]),
        built_at=BUILT,
    )
    assert "Reconsider travel due to &lt;terrorism&gt;." in html
    assert "strictest" not in html  # строжайший = сводному — не повторяем


def test_index_groups_by_level() -> None:
    summary = {"TR": {"consensus": 2}, "FR": {"consensus": 0}, "AF": {"consensus": None}}
    html = pages.index_page(
        lang="en",
        summary=summary,
        names=pages.country_names(summary, "en"),
        strings=STRINGS["en"],
        site_url="https://x.test/",
        slug_map=pages.slugs(summary),
        built_at=BUILT,
    )
    order = [html.index(STRINGS["en"][k]) for k in ("level_2", "level_0", "level_none")]
    assert order == sorted(order)
    assert 'href="turkiye.html"' in html


def test_write_pages_and_sitemap(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    (tmp_path / "en").mkdir()
    (tmp_path / "en" / "old-country.html").write_text("stale", encoding="utf-8")
    run._write_pages(
        tmp_path,
        {"TR": {"consensus": 2, "max": 2}},
        {"TR": DETAIL},
        datetime(2026, 12, 6, tzinfo=UTC),
    )
    assert not (tmp_path / "en" / "old-country.html").exists()
    for lang in pages.LANGS:
        assert (tmp_path / lang / "turkiye.html").exists()
        assert (tmp_path / lang / "index.html").exists()
    sitemap = (tmp_path / "sitemap.xml").read_text(encoding="utf-8")
    assert sitemap.count("<url>") == 8
    assert "https://aytistx.github.io/threat-map/uk/turkiye.html" in sitemap


def _uk_turkey(partial_level: int | None, has_partial: bool = True) -> dict[str, Any]:
    return {
        "sources": [
            {
                "src": "uk",
                "state": "risks",
                "level": 0,
                "partial_level": partial_level,
                "has_partial": has_partial,
                "raw": "See travel advice",
                "regions": [{"level": 2, "text": "within 10km of the border with Syria", "tr": {}}],
                "url": "https://www.gov.uk/foreign-travel-advice/turkey",
                "updated": "2026-12-01T10:00:00+00:00",
            }
        ],
        "missing": [],
        "changes": [],
    }


def _page(detail: dict[str, Any], lang: str = "ru") -> str:
    return pages.country_page(
        "TR",
        lang=lang,
        name="Турция",
        detail=detail,
        summary={"consensus": 0, "max": 0},
        strings=STRINGS[lang],
        site_url="https://x.test/",
        slug_map=pages.slugs(["TR"]),
        built_at=BUILT,
    )


def test_regions_only_warning_is_explained() -> None:
    html = _page(_uk_turkey(2))
    s = STRINGS["ru"]
    regional = s["regional_level"].replace("{level}", s["level_2"])
    assert regional in html
    assert s["seo_regions_only"].replace("{level}", s["level_0"]) in html
    assert s["partial_note"] in html  # и в шапке страницы
    assert '<section class="src l2">' in html  # полоса — по районам, не «обычные меры»


def test_country_level_without_regions_has_no_regions_note() -> None:
    detail = _uk_turkey(None, has_partial=False)
    detail["sources"][0]["regions"] = []
    html = _page(detail, "en")
    assert STRINGS["en"]["seo_regions_only"].split("{")[0] not in html
    assert STRINGS["en"]["partial_note"] not in html
    assert '<section class="src l0">' in html


def test_regional_warning_not_stricter_is_a_side_note() -> None:
    detail = _uk_turkey(None, has_partial=True)
    detail["sources"][0]["level"] = 2
    html = _page(detail, "en")
    assert STRINGS["en"]["partial_unknown"] in html
    assert STRINGS["en"]["seo_regions_only"].split("{")[0] not in html


def test_regions_only_from_region_phrases_without_official_partial_level() -> None:
    # NL/NZ/AT: официального уровня районов нет, строже только фразы о районах (эвристика)
    html = _page(_uk_turkey(None, has_partial=True))
    s = STRINGS["ru"]
    assert s["seo_regions_only"].replace("{level}", s["level_0"]) in html
    assert '<section class="src l2">' in html
