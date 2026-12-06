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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from threatmap import messages
from threatmap.core.notify import (
    hold_reason,
    parse_groups,
    parse_lang,
    parse_recipient,
    place_hits,
    place_level,
    select,
)

log = logging.getLogger("notify")
ROOT = Path(__file__).resolve().parent.parent
WORKER_FILE = ROOT / "site" / "worker.json"
I18N_FILE = ROOT / "site" / "i18n.js"
SITE_URL = "https://aytistx.github.io/threat-map/"
SEND_PAUSE = 0.05  # Telegram: ≈30 сообщений в секунду на бота
MAX_BATCH = 40  # столько операций воркер принимает за вызов (лимит запросов к D1)
SITE_DATA = ROOT / "site" / "data"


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
    """'ok' | 'gone' | 'error'. gone — бот заблокирован или удалён из группы.

    Один повтор после 429 — Telegram сам говорит, сколько ждать.
    """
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
        description = str(_body(r).get("description", ""))
        if r.status_code == 403 or (r.status_code == 400 and "chat not found" in description):
            return "gone"
        if r.status_code == 429:
            wait = _body(r).get("parameters", {}).get("retry_after", 5)
            time.sleep(min(float(wait), 30.0))
            continue
        # Описание ошибки без chat_id: «Bad Request: can't parse entities» и т.п.
        log.warning("sendMessage %s: %s", r.status_code, description)
        return "error"
    return "error"


@dataclass
class Run:
    """Общее состояние одной рассылки: клиент, токены, счётчики, недоступные чаты."""

    client: httpx.Client
    token: str
    base: str
    now: datetime
    site_data: Path
    pause: float = SEND_PAUSE
    strings: dict[str, dict[str, str]] = field(default_factory=dict)
    held_out: Path | None = None
    stats: dict[str, int] = field(default_factory=lambda: {"ok": 0, "gone": 0, "error": 0})
    gone: set[int] = field(default_factory=set)

    @property
    def auth(self) -> dict[str, str]:
        return {"authorization": "Bearer " + derive(self.token, "notify")}

    def call(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        r = self.client.request(method, f"{self.base}{path}", json=body, headers=self.auth)
        r.raise_for_status()
        return _body(r)

    def tr(self, lang: str) -> dict[str, str]:
        return self.strings.get(lang) or self.strings["en"]

    def deliver(self, msgs: list[messages.Message]) -> None:
        for msg in msgs:
            if msg.chat_id in self.gone:
                continue
            result = _send(self.client, self.token, msg)
            self.stats[result] += 1
            if result == "gone":
                self.gone.add(msg.chat_id)
            time.sleep(self.pause)

    def json_file(self, name: str) -> Any:
        path = self.site_data / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def summary(self) -> dict[str, Any]:
        doc = self.json_file("countries.json") or {}
        countries = doc.get("countries")
        return countries if isinstance(countries, dict) else {}

    def report_gone(self) -> None:
        users = sorted(i for i in self.gone if i > 0)
        groups = sorted(i for i in self.gone if i < 0)
        for i in range(0, len(users), MAX_BATCH):
            self.call("POST", "/internal/blocked", {"chat_ids": users[i : i + MAX_BATCH]})
        for i in range(0, len(groups), MAX_BATCH):
            self.call("POST", "/internal/groups_gone", {"group_ids": groups[i : i + MAX_BATCH]})


def step_changes(run: Run, changes: list[dict[str, Any]]) -> str:
    if not changes:
        return "изменений нет"
    reason = hold_reason(changes)
    if reason:
        # Сторож (watchdog.py) по этому файлу откроет issue; подписчикам — ничего
        if run.held_out is not None:
            run.held_out.write_text(
                json.dumps({"reason": reason}, ensure_ascii=False), encoding="utf-8"
            )
        return f"придержано: {reason}"
    countries = sorted({str(c["country"]) for c in changes})
    raw = run.call("POST", "/internal/recipients", {"countries": countries}).get("recipients", [])
    recipients = [x for x in (parse_recipient(r) for r in raw) if x]
    selected = select(changes, recipients, run.now)
    msgs = messages.build(
        selected,
        names={x.chat_id: x.countries for x in recipients},
        langs={x.chat_id: x.lang for x in recipients},
        strings=run.strings,
        site_url=SITE_URL,
        plus=frozenset(x.chat_id for x in recipients if x.plan == "plus"),
    )
    msgs += messages.to_groups(msgs, {x.chat_id: x.groups for x in recipients})
    run.deliver(msgs)
    return f"изменений {len(changes)}, подписчиков {len(recipients)}, сообщений {len(msgs)}"


def step_places(run: Run) -> str:
    users = run.call("GET", "/internal/places").get("users", [])
    details: dict[str, Any] = {}
    updates: list[dict[str, Any]] = []
    msgs: list[messages.Message] = []
    groups: dict[int, tuple[int, ...]] = {}
    for user in users:
        chat_id, lang = int(user["chat_id"]), parse_lang(user.get("lang"))
        groups[chat_id] = parse_groups(user.get("groups"))
        for p in user.get("places", []):
            country = str(p["country"])
            if country not in details:
                details[country] = run.json_file(f"country/{country}.json")
            if not details[country]:
                continue  # страны нет в данных этого запуска — уровень не трогаем
            hits = place_hits(details[country], str(p["place"]), lang)
            level = place_level(hits)
            if level == p.get("last_level"):
                continue
            updates.append(
                {"chat_id": chat_id, "country": country, "place": p["place"], "level": level}
            )
            # Первое наблюдение только запоминаем: человек сам видел район, когда добавлял его
            if p.get("last_level") is None:
                continue
            msgs.append(
                messages.place_message(
                    chat_id,
                    country=country,
                    name=str(p.get("name") or country),
                    place=str(p["place"]),
                    level=level,
                    hits=hits,
                    strings=run.tr(lang),
                    site_url=SITE_URL,
                )
            )
    msgs += messages.to_groups(msgs, groups)
    run.deliver(msgs)
    for i in range(0, len(updates), MAX_BATCH):
        run.call("POST", "/internal/places_update", {"items": updates[i : i + MAX_BATCH]})
    return f"мест {sum(len(u.get('places', [])) for u in users)}, изменилось {len(updates)}"


def step_trips(run: Run) -> str:
    trips = run.call("POST", "/internal/trips_due", {}).get("trips", [])
    summary = run.summary()
    msgs: list[messages.Message] = []
    groups: dict[int, tuple[int, ...]] = {}
    for t in trips:
        chat_id = int(t["chat_id"])
        groups[chat_id] = parse_groups(t.get("groups"))
        msgs.append(
            messages.trip_message(
                chat_id,
                countries={str(k): str(v) for k, v in dict(t.get("countries") or {}).items()},
                start=str(t["start"]),
                end=str(t["end"]),
                summary=summary,
                strings=run.tr(parse_lang(t.get("lang"))),
                site_url=SITE_URL,
            )
        )
    msgs += messages.to_groups(msgs, groups)
    run.deliver(msgs)
    ids = [int(t["id"]) for t in trips]
    # Отмечаем все попытки: повторять сводку каждый час из-за одного сбоя хуже, чем пропустить
    for i in range(0, len(ids), MAX_BATCH):
        run.call("POST", "/internal/trips_sent", {"ids": ids[i : i + MAX_BATCH]})
    return f"сводок поездок {len(trips)}"


def step_weekly(run: Run) -> str:
    users = run.call("POST", "/internal/weekly_due", {}).get("users", [])
    if not users:
        return "недельных сводок 0"
    doc = run.json_file("changes.json") or {}
    border = (run.now - timedelta(days=7)).isoformat()
    week = [c for c in doc.get("changes", []) if str(c.get("at", "")) >= border]
    summary = run.summary()
    msgs: list[messages.Message] = []
    groups: dict[int, tuple[int, ...]] = {}
    for u in users:
        chat_id = int(u["chat_id"])
        groups[chat_id] = parse_groups(u.get("groups"))
        msgs.append(
            messages.weekly_message(
                chat_id,
                countries={str(k): str(v) for k, v in dict(u.get("countries") or {}).items()},
                changes=week,
                summary=summary,
                strings=run.tr(parse_lang(u.get("lang"))),
                site_url=SITE_URL,
            )
        )
    msgs += messages.to_groups(msgs, groups)
    run.deliver(msgs)
    ids = [int(u["chat_id"]) for u in users]
    for i in range(0, len(ids), MAX_BATCH):
        run.call("POST", "/internal/weekly_sent", {"chat_ids": ids[i : i + MAX_BATCH]})
    return f"недельных сводок {len(users)}"


def send(
    changes: list[dict[str, Any]],
    *,
    bot_token: str,
    base: str,
    now: datetime,
    site_data: Path = SITE_DATA,
    client: httpx.Client | None = None,
    pause: float = SEND_PAUSE,
    held_out: Path | None = None,
) -> dict[str, int]:
    """Все виды рассылки за один запуск; счётчики {ok, gone, error}. client — для тестов."""
    with client or httpx.Client(timeout=30) as http:
        run = Run(http, bot_token, base, now, site_data, pause, ui_strings(), held_out=held_out)
        steps: list[tuple[str, Callable[[], str]]] = [
            ("изменения", lambda: step_changes(run, changes)),
            ("районы", lambda: step_places(run)),
            ("поездки", lambda: step_trips(run)),
            ("недельная", lambda: step_weekly(run)),
        ]
        for name, step in steps:
            # Сбой одного вида рассылки не должен останавливать остальные
            try:
                log.info("%s: %s", name, step())
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as err:
                log.warning("%s: сбой %s", name, type(err).__name__)
        try:
            run.report_gone()
        except httpx.HTTPError as err:
            log.warning("отметка недоступных чатов: сбой %s", type(err).__name__)
    log.info("отправка: %s", run.stats)
    return run.stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_send = sub.add_parser("send", help="разослать изменения этого запуска")
    p_send.add_argument("--changes", type=Path, required=True)
    p_send.add_argument("--site-data", type=Path, default=SITE_DATA)
    p_send.add_argument(
        "--held-out", type=Path, default=None, help="куда записать причину задержки"
    )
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
    # Без файла изменений (сбор упал раньше) остальные виды рассылки всё равно идут
    changes = json.loads(args.changes.read_text(encoding="utf-8")) if args.changes.exists() else []
    send(
        changes,
        bot_token=token,
        base=base,
        now=datetime.now(UTC),
        site_data=args.site_data,
        held_out=args.held_out,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
