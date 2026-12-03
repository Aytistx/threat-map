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
