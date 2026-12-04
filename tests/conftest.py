from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def load(rel: str) -> Any:
    return json.loads((FIXTURES / rel).read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def countries_cfg() -> dict[str, Any]:
    return json.loads((ROOT / "config" / "countries.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _offline_inform(monkeypatch: pytest.MonkeyPatch) -> None:
    # Тесты не ходят в сеть: слой INFORM по умолчанию «недоступен»
    import threatmap.run as run

    async def offline(*_: Any) -> Any:
        raise RuntimeError("offline")

    monkeypatch.setattr(run, "_collect_inform", offline)


@pytest.fixture(autouse=True)
def _offline_gdacs(monkeypatch: pytest.MonkeyPatch) -> None:
    import threatmap.run as run

    async def offline() -> str:
        raise RuntimeError("offline")

    monkeypatch.setattr(run, "_fetch_gdacs", offline)
