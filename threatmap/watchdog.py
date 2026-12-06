"""Сторож: issue на GitHub, когда МИД не отвечает несколько сборов подряд или рассылка придержана.

Запускается шагом в collect.yml после рассылки. Решения принимает core/health.py,
здесь — только чтение файлов и вызовы GitHub API.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from threatmap.core.health import (
    HELD_LABEL,
    ISSUE_LABEL,
    ISSUE_PREFIX,
    Issue,
    issue_body,
    plan_issues,
)

log = logging.getLogger("watchdog")
API = "https://api.github.com"


class GitHub:
    def __init__(self, client: httpx.Client, repo: str, token: str) -> None:
        self.client = client
        self.repo = repo
        self.headers = {
            "authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "x-github-api-version": "2022-11-28",
        }

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        r = self.client.request(
            method, f"{API}/repos/{self.repo}{path}", json=body, headers=self.headers
        )
        r.raise_for_status()
        return r.json() if r.content else None

    def open_issues(self, label: str) -> list[Issue]:
        data = self._call("GET", f"/issues?state=open&labels={label}&per_page=100") or []
        return [Issue(int(i["number"]), str(i["title"])) for i in data if "pull_request" not in i]

    def create(self, title: str, body: str, label: str) -> None:
        self._call("POST", "/issues", {"title": title, "body": body, "labels": [label]})

    def close(self, number: int, comment: str) -> None:
        self._call("POST", f"/issues/{number}/comments", {"body": comment})
        self._call("PATCH", f"/issues/{number}", {"state": "closed", "state_reason": "completed"})


def check_sources(gh: GitHub, health: dict[str, Any], run_url: str) -> tuple[int, int]:
    to_open, to_close = plan_issues(health, gh.open_issues(ISSUE_LABEL))
    for src in to_open:
        gh.create(ISSUE_PREFIX + src, issue_body(src, health[src], run_url), ISSUE_LABEL)
    for issue in to_close:
        gh.close(issue.number, f"Источник снова отвечает ({run_url}). Закрываю автоматически.")
    return len(to_open), len(to_close)


def check_held(gh: GitHub, held: dict[str, Any], run_url: str) -> bool:
    # Одного открытого issue достаточно: следующие придержанные запуски не плодят дубли
    if gh.open_issues(HELD_LABEL):
        return False
    body = "\n".join(
        [
            "Рассылка подписчикам придержана: за один сбор пришло подозрительно много событий —",
            "похоже на сломанный парсер, а не на реальные изменения.",
            "",
            f"- Причина: {held.get('reason')}",
            f"- Запуск: {run_url}",
            "",
            "Эти события подписчикам не отправлены (в ленте на карте они есть). Проверьте ленту:",
            "если события настоящие — закройте issue; если парсер сломан — чините адаптер.",
        ]
    )
    gh.create("Рассылка придержана: аномально много событий", body, HELD_LABEL)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--health", type=Path, required=True)
    parser.add_argument("--held", type=Path, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo:
        log.warning("нет GITHUB_TOKEN / GITHUB_REPOSITORY — пропускаю")
        return 0
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    run_url = f"{server}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    with httpx.Client(timeout=30) as client:
        gh = GitHub(client, repo, token)
        if args.health.exists():
            opened, closed = check_sources(
                gh, json.loads(args.health.read_text(encoding="utf-8")), run_url
            )
            log.info("источники: открыто issue %d, закрыто %d", opened, closed)
        if args.held is not None and args.held.exists():
            created = check_held(gh, json.loads(args.held.read_text(encoding="utf-8")), run_url)
            log.info("рассылка придержана, issue %s", "создан" if created else "уже открыт")
    return 0


if __name__ == "__main__":
    sys.exit(main())
