"""Рассылка подписчикам после сбора (шаг notify в collect.yml).

Почему здесь, а не в воркере: у бесплатного воркера 50 подзапросов на вызов, а из
Actions api.telegram.org доступен без таких лимитов. Воркер только отдаёт получателей.

Секреты воркера (NOTIFY_TOKEN, WEBHOOK_SECRET) выводятся из токена бота через HMAC —
Vadym не нужно заводить и синхронизировать их в двух местах.

Лог публичный (репозиторий открытый): chat_id и тексты в него не пишем, только счётчики.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from threatmap import messages
from threatmap.core.notify import parse_recipient, select

log = logging.getLogger("notify")
ROOT = Path(__file__).resolve().parent.parent
WORKER_FILE = ROOT / "site" / "worker.json"
I18N_FILE = ROOT / "site" / "i18n.js"
SITE_URL = "https://aytistx.github.io/threat-map/"
SEND_PAUSE = 0.05  # Telegram: ≈30 сообщений в секунду на бота
MAX_BLOCKED_REPORT = 40


def derive(bot_token: str, purpose: str) -> str:
    return hmac.new(
        bot_token.encode(), f"triporskip:{purpose}".encode(), hashlib.sha256
    ).hexdigest()


def ui_strings() -> dict[str, dict[str, str]]:
    src = I18N_FILE.read_text(encoding="utf-8")
    data: dict[str, dict[str, str]] = json.loads(src[src.index("{") : src.rindex("}") + 1])
    return data


def worker_url() -> str | None:
    env = os.environ.get("WORKER_URL")
    if env:
        return env.rstrip("/")
    if WORKER_FILE.exists():
        url = json.loads(WORKER_FILE.read_text(encoding="utf-8")).get("url")
        return str(url).rstrip("/") if url else None
    return None


def _body(r: httpx.Response) -> dict[str, Any]:
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _send(client: httpx.Client, token: str, msg: messages.Message) -> str:
    """'ok' | 'blocked' | 'error'. Один повтор после 429 — Telegram сам говорит, сколько ждать."""
    payload = {
        "chat_id": msg.chat_id,
        "text": msg.text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": msg.reply_markup,
    }
    for _ in range(2):
        r = client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
        if r.status_code == 200:
            return "ok"
        if r.status_code == 403:
            return "blocked"
        if r.status_code == 429:
            wait = _body(r).get("parameters", {}).get("retry_after", 5)
            time.sleep(min(float(wait), 30.0))
            continue
        # Описание ошибки без chat_id: «Bad Request: can't parse entities» и т.п.
        log.warning("sendMessage %s: %s", r.status_code, _body(r).get("description", ""))
        return "error"
    return "error"


def send(
    changes: list[dict[str, Any]],
    *,
    bot_token: str,
    base: str,
    now: datetime,
    client: httpx.Client | None = None,
    pause: float = SEND_PAUSE,
) -> dict[str, int]:
    """Счётчики отправки {ok, blocked, error}; client — для тестов."""
    stats = {"ok": 0, "blocked": 0, "error": 0}
    if not changes:
        log.info("новых изменений нет — рассылать нечего")
        return stats
    auth = {"authorization": "Bearer " + derive(bot_token, "notify")}
    countries = sorted({str(c["country"]) for c in changes})
    with client or httpx.Client(timeout=30) as client:
        r = client.post(f"{base}/internal/recipients", json={"countries": countries}, headers=auth)
        r.raise_for_status()
        recipients = [
            x for x in (parse_recipient(raw) for raw in r.json().get("recipients", [])) if x
        ]
        selected = select(changes, recipients, now)
        msgs = messages.build(
            selected,
            names={x.chat_id: x.countries for x in recipients},
            langs={x.chat_id: x.lang for x in recipients},
            strings=ui_strings(),
            site_url=SITE_URL,
        )
        blocked: set[int] = set()
        for msg in msgs:
            if msg.chat_id in blocked:
                continue
            result = _send(client, bot_token, msg)
            stats[result] += 1
            if result == "blocked":
                blocked.add(msg.chat_id)
            time.sleep(pause)
        if blocked:
            ids = sorted(blocked)[:MAX_BLOCKED_REPORT]
            client.post(f"{base}/internal/blocked", json={"chat_ids": ids}, headers=auth)
    log.info(
        "изменений %d, стран %d, подписчиков %d, получателей %d, сообщений %d: %s",
        len(changes),
        len(countries),
        len(recipients),
        len(selected),
        len(msgs),
        stats,
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_send = sub.add_parser("send", help="разослать изменения этого запуска")
    p_send.add_argument("--changes", type=Path, required=True)
    p_derive = sub.add_parser("derive", help="секрет воркера из токена бота (в stdout)")
    p_derive.add_argument("purpose", choices=["notify", "webhook"])
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        log.warning("TELEGRAM_BOT_TOKEN не задан — пропускаю")
        return 0
    if args.cmd == "derive":
        sys.stdout.write(derive(token, args.purpose))
        return 0
    base = worker_url()
    if not base:
        log.info("воркер подписок ещё не задеплоен (нет site/worker.json) — пропускаю")
        return 0
    if not args.changes.exists():
        log.info("файла изменений нет — пропускаю")
        return 0
    changes = json.loads(args.changes.read_text(encoding="utf-8"))
    send(changes, bot_token=token, base=base, now=datetime.now(UTC))
    return 0


if __name__ == "__main__":
    sys.exit(main())
