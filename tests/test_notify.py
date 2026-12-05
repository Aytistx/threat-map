from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from threatmap import messages, notify
from threatmap.core.notify import (
    PAID_CATS,
    Recipient,
    Settings,
    is_quiet,
    parse_recipient,
    parse_settings,
    select,
)

NOW = datetime(2026, 12, 5, 18, 0, tzinfo=UTC)
ROOT = Path(__file__).resolve().parent.parent


def change(kind: str, country: str = "TR", src: str | None = "us", **kw: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "country": country,
        "src": src,
        "strength": "high",
        "before": kw.get("before"),
        "after": kw.get("after"),
        "evidence": kw.get("evidence", ""),
        "evidence_tr": kw.get("evidence_tr", {}),
        "url": kw.get("url", "https://travel.state.gov/x"),
        "at": NOW.isoformat(),
    }


def recipient(
    chat_id: int = 1,
    plan: str = "free",
    countries: dict[str, str] | None = None,
    settings: Settings | None = None,
    lang: str = "ru",
) -> Recipient:
    return Recipient(chat_id, lang, plan, settings or Settings(), countries or {"TR": "Турция"})


# ---------- фильтры ----------


def test_free_plan_gets_only_urgent() -> None:
    changes = [
        change("leave_now", evidence="Leave now."),
        change("level_up", before=1, after=2),
        change("wording_changed"),
        change("consensus_up", src=None, before=1, after=2),
    ]
    got = select(changes, [recipient()], NOW)
    assert [c["kind"] for c in got[1]["TR"]] == ["leave_now", "consensus_up"]


def test_plus_plan_respects_categories_and_sources() -> None:
    s = Settings(cats=frozenset({"urgent", "level_up"}), sources=frozenset({"uk"}))
    changes = [
        change("level_up", src="us"),
        change("level_up", src="uk"),
        change("level_down", src="uk"),
        change("consensus_up", src=None),  # без источника — фильтр МИДов не мешает
    ]
    got = select(changes, [recipient(plan="plus", settings=s)], NOW)
    assert [(c["kind"], c["src"]) for c in got[1]["TR"]] == [
        ("level_up", "uk"),
        ("consensus_up", None),
    ]


def test_urgent_can_be_switched_off_and_other_countries_ignored() -> None:
    s = Settings(cats=frozenset())
    assert select([change("leave_now")], [recipient(settings=s)], NOW) == {}
    assert select([change("leave_now", country="EG")], [recipient()], NOW) == {}


def test_quiet_hours_wrap_midnight_and_timezone() -> None:
    s = Settings(quiet_on=True, quiet_from=23, quiet_to=8, tz_minutes=120)
    assert is_quiet(s, datetime(2026, 12, 5, 22, 0, tzinfo=UTC))  # 00:00 по Киеву
    assert not is_quiet(s, datetime(2026, 12, 5, 7, 0, tzinfo=UTC))  # 09:00
    assert is_quiet(
        Settings(quiet_on=True, quiet_from=1, quiet_to=5), datetime(2026, 1, 1, 3, tzinfo=UTC)
    )
    assert not is_quiet(Settings(quiet_on=False), datetime(2026, 1, 1, 0, tzinfo=UTC))


def test_quiet_hours_let_urgent_through_only_when_allowed() -> None:
    night = datetime(2026, 12, 5, 23, 30, tzinfo=UTC)
    loud = Settings(quiet_on=True, quiet_urgent=True)
    silent = Settings(quiet_on=True, quiet_urgent=False)
    assert select([change("leave_now")], [recipient(settings=loud)], night)
    assert select([change("leave_now")], [recipient(settings=silent)], night) == {}
    plus = Settings(cats=frozenset({"urgent", "level_up"}), quiet_on=True)
    assert select([change("level_up")], [recipient(plan="plus", settings=plus)], night) == {}


def test_parse_settings_and_recipient_are_defensive() -> None:
    s = parse_settings({"cats": {"urgent": False, "wording": True, "x": True}, "tz": True})
    assert s.cats == frozenset({"level_up", "wording"})
    assert s.tz_minutes == 0
    assert parse_settings("garbage") == Settings()
    assert parse_recipient({"chat_id": True, "countries": {}}) is None
    assert parse_recipient({"chat_id": 5}) is None
    r = parse_recipient({"chat_id": 5, "countries": {"TR": "Turkey"}, "lang": "pt", "plan": "gold"})
    assert r is not None and r.lang == "en" and r.plan == "free"


def test_paid_cats_match_worker() -> None:
    # Замки на экране настроек (воркер) и фильтр рассылки должны считать платным одно и то же
    js = (ROOT / "worker" / "src" / "logic.js").read_text(encoding="utf-8")
    m = re.search(r"export const PAID_CATS = \[([^\]]*)\]", js)
    assert m
    assert tuple(re.findall(r'"([a-z_]+)"', m.group(1))) == PAID_CATS


# ---------- тексты ----------


STRINGS = notify.ui_strings()


def test_message_text_quote_translation_and_buttons() -> None:
    sel = {
        1: {
            "TR": [
                change(
                    "leave_now", evidence="Leave <now>.", evidence_tr={"ru": "Уезжайте <сейчас>."}
                ),
                change("consensus_up", src=None, before=1, after=3, url=""),
            ]
        }
    }
    msgs = messages.build(
        sel,
        names={1: {"TR": "Турция"}},
        langs={1: "ru"},
        strings=STRINGS,
        site_url="https://x.test/",
    )
    assert len(msgs) == 1
    text = msgs[0].text
    assert text.startswith("<b>🇹🇷 Турция</b>")
    assert "Уезжайте &lt;сейчас&gt;." in text  # перевод на языке подписчика, HTML экранирован
    assert "Leave" not in text
    assert STRINGS["ru"]["level_3"] in text
    kb = msgs[0].reply_markup["inline_keyboard"]
    assert kb[0][0]["web_app"]["url"] == "https://x.test/#country=TR"
    assert kb[1][0]["url"] == "https://travel.state.gov/x"


def test_too_many_countries_collapse_into_one_more_message() -> None:
    per_country = {
        c: [change("leave_now", country=c)] for c in ["TR", "EG", "IL", "LB", "SY", "IR", "IQ"]
    }
    msgs = messages.build(
        {1: per_country}, names={}, langs={1: "en"}, strings=STRINGS, site_url="https://x.test/"
    )
    assert len(msgs) == messages.MAX_COUNTRIES + 1
    assert "2 more" in msgs[-1].text
    assert msgs[0].text.startswith("<b>🇹🇷 TR</b>")  # без названия — код страны


def test_every_language_has_notification_strings() -> None:
    for lang in ("en", "es", "ru", "uk"):
        assert "{n}" in STRINGS[lang]["ntf_more"]
        assert STRINGS[lang]["ntf_open"]


# ---------- отправка ----------


def test_send_flow_with_mock_transport() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        calls.append((request.url.path, body))
        if request.url.path == "/internal/recipients":
            assert request.headers["authorization"] == "Bearer " + notify.derive("T", "notify")
            return httpx.Response(
                200,
                json={
                    "recipients": [
                        {
                            "chat_id": 10,
                            "lang": "en",
                            "plan": "free",
                            "settings": {},
                            "countries": {"TR": "Turkey"},
                        },
                        {
                            "chat_id": 20,
                            "lang": "uk",
                            "plan": "free",
                            "settings": {},
                            "countries": {"TR": "Туреччина"},
                        },
                        {
                            "chat_id": 30,
                            "lang": "en",
                            "plan": "free",
                            "settings": {},
                            "countries": {"EG": "Egypt"},
                        },
                    ]
                },
            )
        if request.url.path.endswith("/sendMessage"):
            sent.append(body["chat_id"])
            assert body["parse_mode"] == "HTML"
            if body["chat_id"] == 20:
                return httpx.Response(
                    403, json={"ok": False, "description": "Forbidden: bot was blocked"}
                )
            return httpx.Response(200, json={"ok": True})
        if request.url.path == "/internal/blocked":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    stats = notify.send(
        [change("leave_now", evidence="Leave now."), change("level_up", country="EG")],
        bot_token="T",
        base="https://w.test",
        now=NOW,
        client=client,
        pause=0,
    )
    assert stats == {"ok": 1, "blocked": 1, "error": 0}
    assert sorted(sent) == [10, 20]  # EG — смена уровня, на бесплатном не рассылается
    assert ("/internal/blocked", {"chat_ids": [20]}) in calls
    assert calls[0][1] == {"countries": ["EG", "TR"]}


def test_send_without_changes_makes_no_requests() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("не должно быть запросов")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert notify.send([], bot_token="T", base="https://w.test", now=NOW, client=client) == {
        "ok": 0,
        "blocked": 0,
        "error": 0,
    }


def test_main_skips_without_token_or_worker(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert notify.main(["send", "--changes", str(tmp_path / "x.json")]) == 0
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "T")
    monkeypatch.delenv("WORKER_URL", raising=False)
    monkeypatch.setattr(notify, "WORKER_FILE", tmp_path / "worker.json")
    assert notify.main(["send", "--changes", str(tmp_path / "x.json")]) == 0


def test_derive_is_stable_and_purpose_specific() -> None:
    assert notify.derive("T", "notify") == notify.derive("T", "notify")
    assert notify.derive("T", "notify") != notify.derive("T", "webhook")
    assert re.fullmatch(r"[0-9a-f]{64}", notify.derive("T", "webhook"))  # годится для secret_token
