"""История в ветке data: state.json (снимок прошлого запуска) + changes.jsonl (лента событий).

JSONL вместо SQLite: текстовый формат даёт читаемый diff в git и не
перезаписывает файл целиком на каждом коммите.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from threatmap.core.changes import EMPTY_STATE, SnapshotEntry, State
from threatmap.core.models import Signal, SignalKind, Strength

STATE_FILE = "state.json"
CHANGES_FILE = "changes.jsonl"


def load_state(directory: Path) -> State:
    path = directory / STATE_FILE
    if not path.exists():
        return EMPTY_STATE
    data = json.loads(path.read_text(encoding="utf-8"))
    return State(
        advisories={
            k: SnapshotEntry(
                level=v["level"],
                partial_level=v["partial_level"],
                has_partial=v["has_partial"],
                excerpt_hash=v["excerpt_hash"],
                flags=tuple(v["flags"]),
                excerpt=v.get("excerpt", ""),
            )
            for k, v in data["advisories"].items()
        },
        consensus=data["consensus"],
        # Снимки до появления версии сняты первым набором детекторов
        detectors=int(data.get("detectors", 1)),
        since={k: datetime.fromisoformat(v) for k, v in data.get("since", {}).items()},
        # Снимки до появления версий сняты первой версией разбора у всех источников
        parsers={str(k): int(v) for k, v in data.get("parsers", {}).items()},
        coverage={str(k): tuple(v) for k, v in data.get("coverage", {}).items()},
    )


def save_state(directory: Path, state: State) -> None:
    data = {
        "advisories": {
            k: {
                "level": e.level,
                "partial_level": e.partial_level,
                "has_partial": e.has_partial,
                "excerpt_hash": e.excerpt_hash,
                "flags": [str(f) for f in e.flags],
                # Пустую выдержку не пишем: у большинства источников её нет, файл не раздуваем
                **({"excerpt": e.excerpt} if e.excerpt else {}),
            }
            for k, e in sorted(state.advisories.items())
        },
        "consensus": dict(sorted(state.consensus.items())),
        "detectors": state.detectors,
        "parsers": dict(sorted(state.parsers.items())),
        "coverage": {k: list(v) for k, v in sorted(state.coverage.items())},
        "since": {k: v.isoformat() for k, v in sorted(state.since.items())},
    }
    directory.mkdir(parents=True, exist_ok=True)
    (directory / STATE_FILE).write_text(
        json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8"
    )


def signal_to_dict(sig: Signal) -> dict[str, Any]:
    extra = {"previous": sig.previous} if sig.previous else {}
    return {
        "kind": str(sig.kind),
        "country": sig.country,
        "src": sig.source,
        "strength": str(sig.strength),
        "before": sig.before,
        "after": sig.after,
        "evidence": sig.evidence,
        "url": sig.url,
        "at": sig.detected_at.isoformat(),
        **extra,
    }


def signal_from_dict(d: dict[str, Any]) -> Signal:
    return Signal(
        kind=SignalKind(d["kind"]),
        country=d["country"],
        source=d["src"],
        strength=Strength(d["strength"]),
        evidence=d["evidence"],
        url=d["url"],
        detected_at=datetime.fromisoformat(d["at"]),
        before=d.get("before"),
        after=d.get("after"),
        previous=d.get("previous", ""),
    )


def append_changes(directory: Path, signals: Iterable[Signal]) -> int:
    lines = [json.dumps(signal_to_dict(s), ensure_ascii=False) for s in signals]
    if lines:
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / CHANGES_FILE).open("a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return len(lines)


def load_changes(directory: Path) -> list[Signal]:
    path = directory / CHANGES_FILE
    if not path.exists():
        return []
    return [
        signal_from_dict(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
