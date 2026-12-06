"""Сторож источников (чисто, без I/O).

Если МИД молча перестал отвечать, подписчик не получит предупреждение и будет думать,
что всё спокойно. Поэтому считаем сбои подряд по каждому источнику, и после
FAIL_THRESHOLD сбоев подряд открывается issue на GitHub (threatmap/watchdog.py).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

# Сбор идёт раз в час, и разовые сбои сети обычны: три подряд — уже не случайность
FAIL_THRESHOLD = 3
ISSUE_LABEL = "source-down"
ISSUE_PREFIX = "Источник не отвечает: "
HELD_LABEL = "notify-held"


def update_health(
    prev: Mapping[str, Any], results: Mapping[str, tuple[bool, str | None]], now: datetime
) -> dict[str, dict[str, Any]]:
    """{источник: {fails, since, last_ok, failure}} после этого запуска.

    results — {источник: (ok, текст сбоя)}. Источники, которых в запуске нет (отключены
    в конфиге), из файла выпадают: следить за ними незачем.
    """
    out: dict[str, dict[str, Any]] = {}
    stamp = now.isoformat()
    for src, (ok, failure) in sorted(results.items()):
        old_raw = prev.get(src)
        old: Mapping[str, Any] = old_raw if isinstance(old_raw, Mapping) else {}
        if ok:
            out[src] = {"fails": 0, "since": None, "last_ok": stamp, "failure": None}
            continue
        fails = int(old.get("fails") or 0) + 1
        out[src] = {
            "fails": fails,
            "since": old.get("since") if fails > 1 and old.get("since") else stamp,
            "last_ok": old.get("last_ok"),
            "failure": (failure or "")[:300],
        }
    return out


@dataclass(frozen=True, slots=True)
class Issue:
    number: int
    title: str


def source_of(title: str) -> str | None:
    if not title.startswith(ISSUE_PREFIX):
        return None
    return title[len(ISSUE_PREFIX) :].strip() or None


def plan_issues(
    health: Mapping[str, Mapping[str, Any]], open_issues: Iterable[Issue]
) -> tuple[list[str], list[Issue]]:
    """(источники, по которым открыть issue; issue, которые закрыть — источник ожил)."""
    by_src: dict[str, Issue] = {}
    for issue in open_issues:
        src = source_of(issue.title)
        if src:
            by_src[src] = issue
    to_open = [
        src
        for src, h in sorted(health.items())
        if int(h.get("fails") or 0) >= FAIL_THRESHOLD and src not in by_src
    ]
    to_close = [
        issue
        for src, issue in sorted(by_src.items())
        if src in health and int(health[src].get("fails") or 0) == 0
    ]
    return to_open, to_close


def issue_body(src: str, h: Mapping[str, Any], run_url: str) -> str:
    return "\n".join(
        [
            f"Источник `{src}` не ответил {h.get('fails')} сборов подряд.",
            "",
            f"- Сбои с: {h.get('since') or '?'}",
            f"- Последний успешный сбор: {h.get('last_ok') or 'нет данных'}",
            f"- Ошибка: `{h.get('failure') or '?'}`",
            f"- Запуск: {run_url}",
            "",
            "На карте у этого МИДа показываются последние сохранённые данные с пометкой "
            "«временно недоступен»; уведомления по нему не приходят, пока он не ответит.",
            "Issue закроется сам, когда источник снова ответит.",
        ]
    )
