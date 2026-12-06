"""Сквозной прогон точки входа на фикстурах: аргументы CLI, история, запись JSON."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

import threatmap.run as run
from threatmap.adapters import ca_gac, us_state
from threatmap.core.models import Advisory

from .conftest import load


def _fake_collect(levels_shift: int = 0) -> Any:
    async def collect(now: datetime, cfg: dict[str, Any]) -> tuple[list[Advisory], dict[str, Any]]:
        items = list(
            us_state.parse(
                load("us/advisories.json"),
                fetched_at=now,
                iso3_to_iso2=cfg["iso3_to_iso2"],
                overrides=cfg["us_link_overrides"],
            ).advisories
        )
        items += ca_gac.parse(load("ca/index-updated.json"), fetched_at=now).advisories
        runs = {"us": run.SourceRun(ok=True), "ca": run.SourceRun(ok=True), "uk": run.SourceRun()}
        runs["uk"].failure = "недоступен"
        return items, runs

    return collect


def test_main_end_to_end_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "collect", _fake_collect())
    out, state = tmp_path / "out", tmp_path / "state"
    args = ["--out", str(out), "--state", str(state), "--no-translate"]
    assert run.main(args) == 0
    assert run.main(args) == 0
    countries = json.loads((out / "countries.json").read_text(encoding="utf-8"))["countries"]
    assert countries["UA"]["consensus"] == 3
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["sources"]["uk"]["ok"] is False
    assert json.loads((out / "changes.json").read_text(encoding="utf-8"))["changes"] == []
    assert (state / "state.json").exists()
    # RSS: общая лента и пустая лента у каждой страны — подписаться можно заранее
    assert ET.parse(out / "feed.xml").getroot().tag == "rss"
    ua = ET.parse(out / "feed" / "UA.xml").getroot()
    assert ua.findtext("channel/title") == "Trip or Skip: Ukraine"
    assert {p.stem for p in (out / "feed").glob("*.xml")} == set(countries)


def test_new_scored_source_gives_no_consensus_signals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Добавились NL и NZ с «не ехать»: медиана выросла 0 → 2, но это смена
    # состава источников, а не событие в мире
    from threatmap.core.models import LevelReading

    from .test_merge_view import adv

    def collector(sources: dict[str, int]) -> Any:
        async def collect(now: datetime, cfg: dict[str, Any]) -> tuple[list[Advisory], Any]:
            items = [adv(src, "EE", LevelReading(lvl)) for src, lvl in sources.items()]  # type: ignore[arg-type]
            return items, {src: run.SourceRun(ok=True) for src in sources}

        return collect

    out, state, notify = tmp_path / "out", tmp_path / "state", tmp_path / "notify.json"
    args = ["--out", str(out), "--state", str(state), "--no-translate", "--notify-out", str(notify)]
    monkeypatch.setattr(run, "collect", collector({"us": 0, "ca": 0}))
    assert run.main(args) == 0
    monkeypatch.setattr(run, "collect", collector({"us": 0, "ca": 0, "nl": 3, "nz": 3}))
    assert run.main(args) == 0
    changes = json.loads((out / "changes.json").read_text(encoding="utf-8"))["changes"]
    assert not [c for c in changes if c["kind"] == "consensus_up"]
    # Следующий запуск с тем же составом уже ловит рост как обычно
    monkeypatch.setattr(run, "collect", collector({"us": 3, "ca": 3, "nl": 3, "nz": 3}))
    assert run.main(args) == 0
    changes = json.loads((out / "changes.json").read_text(encoding="utf-8"))["changes"]
    assert [c["kind"] for c in changes if c["kind"] == "consensus_up"] == ["consensus_up"]
    # Рассылке — только изменения этого запуска, а не вся история
    fresh = json.loads(notify.read_text(encoding="utf-8"))
    assert {c["kind"] for c in fresh} >= {"consensus_up"}
    assert all(c["at"] == fresh[0]["at"] for c in fresh)
    assert run.main(args) == 0
    assert json.loads(notify.read_text(encoding="utf-8")) == []


def test_output_is_split_into_summary_and_country_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run, "collect", _fake_collect())
    out = tmp_path / "out"
    (out / "country").mkdir(parents=True)
    (out / "country" / "ZZ.json").write_text("{}", encoding="utf-8")  # страны больше нет
    assert run.main(["--out", str(out), "--no-translate"]) == 0
    summary = json.loads((out / "countries.json").read_text(encoding="utf-8"))["countries"]
    # В сводке — только поля для раскраски, без источников и выдержек
    assert set(summary["UA"]) == {"consensus", "max", "partial", "spread"}
    detail = json.loads((out / "country" / "UA.json").read_text(encoding="utf-8"))
    assert detail["consensus"] == summary["UA"]["consensus"] and detail["sources"]
    assert not (out / "country" / "ZZ.json").exists()
    assert {p.stem for p in (out / "country").glob("*.json")} == set(summary)


def test_country_files_carry_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "collect", _fake_collect())
    out, state = tmp_path / "out", tmp_path / "state"
    args = ["--out", str(out), "--state", str(state), "--no-translate"]
    assert run.main(args) == 0
    assert run.main(args) == 0
    detail = json.loads((out / "country" / "UA.json").read_text(encoding="utf-8"))
    # Источник ведётся с первого запуска — один отрезок с текущим уровнем
    us = detail["history"]["us"]
    assert len(us) == 1 and us[0]["level"] == 3 and us[0]["from"] < us[0]["to"]


def test_new_disasters_state_file(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from threatmap.adapters import gdacs

    def ev(eid: str, alert: str) -> gdacs.Event:
        return gdacs.Event(
            id=eid,
            type="EQ",
            alert=alert,
            country="TR",
            countries=["TR"],
            countries_text="Turkey",
            title="Quake",
            lat=0.0,
            lon=0.0,
            start=None,
            end=None,
            current=True,
            url="https://gdacs.org/x",
        )

    now = datetime(2026, 12, 6, tzinfo=UTC)
    assert run._new_disasters(tmp_path, [ev("1", "Red")], now) == []  # первый запуск — молча
    fresh = run._new_disasters(tmp_path, [ev("1", "Red"), ev("2", "Orange")], now)
    assert [(d["country"], d["alert"]) for d in fresh] == [("TR", "Orange")]
    assert run._new_disasters(None, [ev("3", "Red")], now) == []
    assert run._new_disasters(tmp_path, None, now) == []


def test_update_health_file(tmp_path: Path) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    now = datetime(2026, 12, 6, tzinfo=UTC)
    runs: dict[str, Any] = {
        "us": SimpleNamespace(ok=False, failure="Timeout"),
        "uk": SimpleNamespace(ok=True, failure=None),
    }
    run._update_health(tmp_path, runs, now)
    run._update_health(tmp_path, runs, now)
    health = json.loads((tmp_path / "health.json").read_text(encoding="utf-8"))
    assert health["us"]["fails"] == 2 and health["uk"]["fails"] == 0
