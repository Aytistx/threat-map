from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from threatmap import watchdog
from threatmap.core.health import (
    FAIL_THRESHOLD,
    ISSUE_PREFIX,
    Issue,
    plan_issues,
    source_of,
    update_health,
)
from threatmap.core.notify import HOLD_TOTAL, HOLD_URGENT, hold_reason

T0 = datetime(2026, 12, 6, tzinfo=UTC)


def test_update_health_counts_streaks_and_resets() -> None:
    h: dict[str, Any] = {}
    for i in range(3):
        h = update_health(
            h, {"us": (False, "Timeout"), "uk": (True, None)}, T0 + timedelta(hours=i)
        )
    assert h["us"]["fails"] == 3
    assert h["us"]["since"] == T0.isoformat()  # начало серии не сдвигается
    assert h["us"]["last_ok"] is None
    assert h["uk"] == {
        "fails": 0,
        "since": None,
        "last_ok": (T0 + timedelta(hours=2)).isoformat(),
        "failure": None,
    }
    h = update_health(h, {"us": (True, None)}, T0 + timedelta(hours=5))
    assert h["us"]["fails"] == 0
    assert "uk" not in h  # отключённый источник выпадает


def test_plan_issues_open_once_and_close_on_recovery() -> None:
    health = {
        "us": {"fails": FAIL_THRESHOLD},
        "de": {"fails": FAIL_THRESHOLD - 1},
        "jp": {"fails": 0},
        "nz": {"fails": 5},
    }
    open_issues = [Issue(1, ISSUE_PREFIX + "jp"), Issue(2, ISSUE_PREFIX + "nz"), Issue(3, "Другое")]
    to_open, to_close = plan_issues(health, open_issues)
    assert to_open == ["us"]  # de ещё не дошёл до порога, nz уже открыт
    assert [i.number for i in to_close] == [1]
    assert source_of("Другое") is None


def test_hold_reason_thresholds() -> None:
    assert hold_reason([{"kind": "level_up"}] * HOLD_TOTAL) is None
    assert hold_reason([{"kind": "level_up"}] * (HOLD_TOTAL + 1))
    assert hold_reason([{"kind": "leave_now"}] * (HOLD_URGENT + 1))
    assert hold_reason([{"kind": "leave_now"}] * HOLD_URGENT) is None


def test_watchdog_main_creates_and_closes(monkeypatch: Any, tmp_path: Path) -> None:
    calls: list[tuple[str, str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        assert request.headers["authorization"] == "Bearer tok"
        if request.method == "GET" and "source-down" in str(request.url):
            return httpx.Response(200, json=[{"number": 9, "title": ISSUE_PREFIX + "jp"}])
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(201, json={})

    real_client = httpx.Client
    monkeypatch.setattr(
        watchdog.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    health = tmp_path / "health.json"
    health.write_text(
        json.dumps({"us": {"fails": 4, "failure": "HTTP 503"}, "jp": {"fails": 0}}),
        encoding="utf-8",
    )
    held = tmp_path / "held.json"
    held.write_text(json.dumps({"reason": "событий за сбор: 500"}), encoding="utf-8")
    assert watchdog.main(["--health", str(health), "--held", str(held)]) == 0
    created = [b for m, p, b in calls if m == "POST" and p.endswith("/issues")]
    assert [c["title"] for c in created] == [
        ISSUE_PREFIX + "us",
        "Рассылка придержана: аномально много событий",
    ]
    assert "HTTP 503" in created[0]["body"] and "/actions/runs/42" in created[0]["body"]
    assert (
        "PATCH",
        "/repos/o/r/issues/9",
        {"state": "closed", "state_reason": "completed"},
    ) in calls


def test_watchdog_without_token_skips(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert watchdog.main(["--health", str(tmp_path / "x.json")]) == 0
