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
        **({"previous": kw["previous"]} if "previous" in kw else {}),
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


class FakeWorld:
    """Воркер и Telegram в одном обработчике MockTransport."""

    def __init__(self, recipients: list[dict[str, Any]] | None = None, **internal: Any) -> None:
        self.recipients = recipients or []
        self.internal = internal
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.sent: list[dict[str, Any]] = []
        self.blocked_ids: set[int] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}") if request.content else {}
        path = request.url.path
        self.calls.append((path, body))
        if path.endswith("/sendMessage"):
            self.sent.append(body)
            assert body["parse_mode"] == "HTML"
            if body["chat_id"] in self.blocked_ids:
                return httpx.Response(403, json={"ok": False, "description": "Forbidden"})
            return httpx.Response(200, json={"ok": True})
        assert request.headers["authorization"] == "Bearer " + notify.derive("T", "notify")
        if path == "/internal/recipients":
            return httpx.Response(200, json={"recipients": self.recipients})
        key = path.rsplit("/", 1)[1]
        if key in self.internal:
            return httpx.Response(200, json=self.internal[key])
        defaults = {
            "places": {"users": []},
            "trips_due": {"trips": []},
            "weekly_due": {"users": []},
        }
        return httpx.Response(200, json=defaults.get(key, {"ok": True}))

    def paths(self) -> list[str]:
        return [p for p, _ in self.calls]


def run_send(world: FakeWorld, changes: list[dict[str, Any]], site_data: Path) -> dict[str, int]:
    client = httpx.Client(transport=httpx.MockTransport(world))
    return notify.send(
        changes,
        bot_token="T",
        base="https://w.test",
        now=NOW,
        site_data=site_data,
        client=client,
        pause=0,
    )


def test_send_flow_with_mock_transport(tmp_path: Path) -> None:
    world = FakeWorld(
        [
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
    )
    world.blocked_ids = {20}
    stats = run_send(
        world,
        [change("leave_now", evidence="Leave now."), change("level_up", country="EG")],
        tmp_path,
    )
    assert stats == {"ok": 1, "gone": 1, "error": 0}
    assert sorted(m["chat_id"] for m in world.sent) == [10, 20]  # EG — смена уровня, только Plus
    assert ("/internal/blocked", {"chat_ids": [20]}) in world.calls
    assert world.calls[0][1] == {"countries": ["EG", "TR"]}


def test_without_changes_other_steps_still_run(tmp_path: Path) -> None:
    world = FakeWorld()
    assert run_send(world, [], tmp_path) == {"ok": 0, "gone": 0, "error": 0}
    assert "/internal/recipients" not in world.paths()
    assert {"/internal/places", "/internal/trips_due", "/internal/weekly_due"} <= set(world.paths())


def test_plus_trip_groups_and_before_after(tmp_path: Path) -> None:
    world = FakeWorld(
        [
            {
                "chat_id": 7,
                "lang": "ru",
                "plan": "plus",
                "settings": {"cats": {"wording": True}},
                "countries": {"TR": "Турция", "MX": "Мексика"},
                "trip_countries": ["MX"],
                "groups": [-100],
            }
        ]
    )
    changes = [
        change("wording_changed", country="TR", evidence="New text", previous="Old text"),
        change(
            "level_down", country="MX", src="uk", before=2, after=1
        ),  # выкл. в настройках, но поездка
    ]
    run_send(world, changes, tmp_path)
    to_user = [m for m in world.sent if m["chat_id"] == 7]
    to_group = [m for m in world.sent if m["chat_id"] == -100]
    assert len(to_user) == 2 and len(to_group) == 2
    tr_text = next(m["text"] for m in to_user if "Турция" in m["text"])
    assert "Было" in tr_text and "Old text" in tr_text and "Стало" in tr_text
    # В группе web_app-кнопки заменены ссылками
    assert "url" in to_group[0]["reply_markup"]["inline_keyboard"][0][0]
    assert "web_app" not in to_group[0]["reply_markup"]["inline_keyboard"][0][0]


def test_free_user_with_trip_and_groups_in_payload_gets_nothing_extra(tmp_path: Path) -> None:
    world = FakeWorld(
        [
            {
                "chat_id": 8,
                "lang": "en",
                "plan": "free",
                "settings": {},
                "countries": {"MX": "Mexico"},
                "trip_countries": ["MX"],
                "groups": [-1],
            }
        ]
    )
    run_send(world, [change("level_up", country="MX")], tmp_path)
    assert world.sent == []


def write_site(tmp: Path, detail: dict[str, Any] | None = None) -> Path:
    data = tmp / "data"
    (data / "country").mkdir(parents=True)
    (data / "countries.json").write_text(
        json.dumps(
            {"countries": {"TR": {"consensus": 1, "max": 2}, "EG": {"consensus": 2, "max": 2}}}
        ),
        encoding="utf-8",
    )
    (data / "changes.json").write_text(
        json.dumps({"changes": [change("level_up", country="TR", before=1, after=2)]}),
        encoding="utf-8",
    )
    if detail:
        (data / "country" / "TR.json").write_text(json.dumps(detail), encoding="utf-8")
    return data


TR_DETAIL = {
    "sources": [
        {
            "src": "uk",
            "regions": [
                {
                    "level": 2,
                    "text": "FCDO advises against all but essential travel to Hakkari",
                    "tr": {},
                },
                {
                    "level": 3,
                    "text": "within 10km of the border with Syria",
                    "tr": {"ru": "в 10 км от границы с Сирией"},
                },
            ],
        },
        {
            "src": "de",
            "regions": [{"level": 2, "text": "Von Reisen nach Hakkâri wird abgeraten", "tr": {}}],
        },
    ]
}


def test_places_first_seen_silent_then_change_notifies(tmp_path: Path) -> None:
    site = write_site(tmp_path, TR_DETAIL)
    places = {
        "users": [
            {
                "chat_id": 7,
                "lang": "ru",
                "groups": [],
                "places": [
                    {"country": "TR", "name": "Турция", "place": "Hakkari", "last_level": None},
                    {"country": "TR", "name": "Турция", "place": "Antalya", "last_level": 2},
                    {"country": "TR", "name": "Турция", "place": "Van", "last_level": -1},
                ],
            }
        ]
    }
    world = FakeWorld(places=places)
    run_send(world, [], site)
    update = next(b for p, b in world.calls if p == "/internal/places_update")
    by_place = {i["place"]: i["level"] for i in update["items"]}
    # Hakkari найден и с «â» в немецком тексте; первое наблюдение — без сообщения
    assert by_place == {"Hakkari": 2, "Antalya": -1}
    assert len(world.sent) == 1
    assert "Antalya" in world.sent[0]["text"]
    assert "больше не выделяют" in world.sent[0]["text"]


def test_trip_summary_and_weekly(tmp_path: Path) -> None:
    site = write_site(tmp_path)
    world = FakeWorld(
        trips_due={
            "trips": [
                {
                    "id": 3,
                    "chat_id": 7,
                    "lang": "en",
                    "countries": {"TR": "Turkey", "EG": "Egypt"},
                    "start": "2026-12-07",
                    "end": "2026-12-09",
                    "groups": [],
                }
            ]
        },
        weekly_due={
            "users": [
                {
                    "chat_id": 7,
                    "lang": "en",
                    "countries": {"TR": "Turkey", "EG": "Egypt"},
                    "groups": [],
                }
            ]
        },
    )
    run_send(world, [], site)
    trip, weekly = world.sent
    assert "Your trip: 2026-12-07 – 2026-12-09" in trip["text"]
    assert "Turkey</b> — " + STRINGS["en"]["level_1"] in trip["text"]
    assert "strictest: " + STRINGS["en"]["level_2"] in trip["text"]
    assert "Your week" in weekly["text"]
    assert "No changes this week" in weekly["text"]  # у Египта изменений нет
    assert ("/internal/trips_sent", {"ids": [3]}) in world.calls
    assert ("/internal/weekly_sent", {"chat_ids": [7]}) in world.calls


def test_one_failing_step_does_not_stop_others(tmp_path: Path) -> None:
    class Broken(FakeWorld):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.path == "/internal/places":
                return httpx.Response(500)
            return super().__call__(request)

    world = Broken()
    run_send(world, [], tmp_path)
    assert "/internal/weekly_due" in world.paths()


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


def test_new_disasters_first_run_silent_then_only_new_orange_red() -> None:
    from threatmap.core.notify import new_disasters

    ev = [
        {
            "id": "EQ1",
            "alert": "Red",
            "countries": ["TR", "SY"],
            "title": "Earthquake",
            "current": True,
        },
        {"id": "FL1", "alert": "Green", "countries": ["TR"], "title": "Flood", "current": True},
    ]
    out, seen = new_disasters(ev, [], NOW)
    assert out == [] and seen == ["EQ1", "FL1"]
    ev2 = [
        *ev,
        {
            "id": "TC9",
            "alert": "Orange",
            "countries": ["PH"],
            "title": "Cyclone",
            "type": "TC",
            "current": True,
        },
    ]
    out, seen = new_disasters(ev2, seen, NOW)
    assert [(c["kind"], c["country"]) for c in out] == [("disaster", "PH")]
    assert seen[-1] == "TC9"


def test_disaster_is_paid_category_and_message_text() -> None:
    d = {
        **change("disaster", country="PH", src=None, evidence="Typhoon X"),
        "alert": "Orange",
        "type": "TC",
    }
    assert select([d], [recipient(countries={"PH": "Филиппины"})], NOW) == {}
    plus = Settings(cats=frozenset({"urgent", "disaster"}))
    got = select([d], [recipient(plan="plus", settings=plus, countries={"PH": "Филиппины"})], NOW)
    msg = messages.build(
        got, names={1: {"PH": "Филиппины"}}, langs={1: "ru"}, strings=STRINGS, site_url="https://x/"
    )
    assert STRINGS["ru"]["gdacs_type_TC"] in msg[0].text
    assert "Typhoon X" in msg[0].text


def test_place_matching_word_boundary() -> None:
    from threatmap.core.notify import NOT_MENTIONED, place_hits, place_level

    detail = {
        "sources": [
            {
                "src": "us",
                "regions": [{"level": 3, "text": "Do not travel to Vancouver area", "tr": {}}],
            }
        ]
    }
    assert place_level(place_hits(detail, "Van", "en")) == NOT_MENTIONED
    assert place_level(place_hits(detail, "vancouver", "en")) == 3
    assert place_hits({"sources": "garbage"}, "Van", "en") == []


def test_hold_writes_marker_and_sends_nothing(tmp_path: Path) -> None:
    world = FakeWorld(
        [
            {
                "chat_id": 1,
                "lang": "en",
                "plan": "free",
                "settings": {},
                "countries": {"TR": "Turkey"},
            }
        ]
    )
    held = tmp_path / "held.json"
    client = httpx.Client(transport=httpx.MockTransport(world))
    notify.send(
        [change("leave_now")] * 40,
        bot_token="T",
        base="https://w.test",
        now=NOW,
        site_data=tmp_path,
        client=client,
        pause=0,
        held_out=held,
    )
    assert world.sent == []
    assert "/internal/recipients" not in world.paths()
    assert "срочных" in json.loads(held.read_text(encoding="utf-8"))["reason"]
