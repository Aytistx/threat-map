from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from threatmap import storage
from threatmap.core.changes import EMPTY_STATE, detect, drop_blinks, snapshot, text_flags
from threatmap.core.models import LevelReading as R
from threatmap.core.models import SignalKind as K
from threatmap.core.models import Strength
from threatmap.output import feed_doc, fresh_week, recent_by_country

from .conftest import NOW
from .test_merge_view import adv

LATER = NOW + timedelta(hours=3)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The Department ordered the departure of non-emergency employees.", {K.STAFF_DEPARTURE}),
        ("The embassy is no longer on ordered departure status.", set()),
        ("U.S. citizens should leave immediately.", {K.LEAVE_NOW}),
        ("Depart while commercial options are available.", {K.LEAVE_NOW}),
        ("The U.S. Embassy suspended operations in March.", {K.EMBASSY_SUSPENDED}),
        (
            "Die Botschaft ist geschlossen. Es gilt eine Ausreiseaufforderung.",
            {K.EMBASSY_SUSPENDED, K.LEAVE_NOW},
        ),
        ("Exercise normal precautions.", set()),
        (
            "De Nederlandse ambassade in Sana’a is gesloten en kan u niet helpen.",
            {K.EMBASSY_SUSPENDED},
        ),
        ("Bent u in Bahrein? Verlaat het land als dat op een veilige manier kan.", {K.LEAVE_NOW}),
        ("Het personeel van de ambassade is tijdelijk vertrokken.", {K.STAFF_DEPARTURE}),
        # «Не может помочь» и «нет посольства» — не закрытие
        ("De Nederlandse ambassade kan u niet helpen als u in de problemen komt.", set()),
        ("Nederland heeft geen ambassade in Nicaragua.", set()),
        ("De ambassade is niet meer gesloten.", set()),
    ],
)
def test_text_flags(text: str, expected: set[K]) -> None:
    assert set(text_flags(text)) == expected


def test_first_run_gives_no_signals() -> None:
    items = [adv("us", "UA", R(3))]
    assert detect(EMPTY_STATE, items, {"UA": 3}, at=NOW) == []


def test_level_up_down_and_consensus() -> None:
    prev = snapshot([adv("us", "UA", R(2)), adv("uk", "UA", R(3))], {"UA": 2})
    now_items = [adv("us", "UA", R(3)), adv("uk", "UA", R(2))]
    signals = detect(prev, now_items, {"UA": 3}, at=LATER)
    kinds = {(s.kind, s.source) for s in signals}
    assert (K.LEVEL_UP, "us") in kinds
    assert (K.LEVEL_DOWN, "uk") in kinds
    up = next(s for s in signals if s.kind is K.LEVEL_UP)
    assert (up.before, up.after, up.strength) == (2, 3, Strength.MEDIUM)
    consensus = next(s for s in signals if s.kind is K.CONSENSUS_UP)
    assert (consensus.before, consensus.after, consensus.source) == (2, 3, None)


def test_text_signal_fires_only_on_appearance() -> None:
    calm = adv("us", "XX", R(2), text="Reconsider travel.")
    alarm = adv("us", "XX", R(2), text="Reconsider travel. U.S. citizens should leave immediately.")
    s1 = detect(snapshot([calm], {}), [alarm], {}, at=LATER)
    assert [s.kind for s in s1] == [K.LEAVE_NOW]
    assert "leave immediately" in s1[0].evidence
    # Фраза осталась в тексте — повторно не срабатывает
    assert detect(snapshot([alarm], {}), [alarm], {}, at=LATER) == []


def test_wording_change_only_when_level_same() -> None:
    a = adv("uk", "FR", R(0), excerpt="Demonstrations possible.")
    b = adv("uk", "FR", R(0), excerpt="Large demonstrations expected this week.")
    [sig] = detect(snapshot([a], {}), [b], {}, at=LATER)
    assert sig.kind is K.WORDING_CHANGED and sig.strength is Strength.LOW
    # Прежний текст сохраняется — чтобы показать «было / стало»
    assert sig.previous == "Demonstrations possible."
    assert sig.evidence == "Large demonstrations expected this week."


def test_wording_previous_survives_storage(tmp_path: Path) -> None:
    a = adv("us", "FR", R(1), excerpt="Old text.")
    b = adv("us", "FR", R(1), excerpt="New text.")
    state = snapshot([a], {})
    storage.save_state(tmp_path, state)
    loaded = storage.load_state(tmp_path)
    assert loaded == state
    [sig] = detect(loaded, [b], {}, at=LATER)
    storage.append_changes(tmp_path, [sig])
    assert storage.load_changes(tmp_path)[0].previous == "Old text."


def test_snapshot_keeps_excerpt_only_for_wording_sources() -> None:
    # Выдержки остальных источников не нужны детекторам — state.json не раздуваем
    st = snapshot([adv("ca", "FR", R(1), excerpt="X."), adv("uk", "FR", R(1), excerpt="Y.")], {})
    assert st.advisories["ca:FR"].excerpt == ""
    assert st.advisories["uk:FR"].excerpt == "Y."


def test_wording_change_from_old_state_without_excerpt() -> None:
    # Снимки до этой версии выдержку не хранили: сигнал есть, «было» пустое
    a = adv("uk", "FR", R(0), excerpt="A.")
    prev = snapshot([a], {})
    prev = replace(prev, advisories={k: replace(v, excerpt="") for k, v in prev.advisories.items()})
    [sig] = detect(prev, [adv("uk", "FR", R(0), excerpt="B.")], {}, at=LATER)
    assert sig.previous == ""


def test_new_country_is_not_event() -> None:
    prev = snapshot([adv("us", "UA", R(3))], {})
    assert detect(prev, [adv("us", "UA", R(3)), adv("us", "XK", R(1))], {}, at=LATER) == []


def test_storage_roundtrip(tmp_path: Path) -> None:
    state = snapshot([adv("us", "UA", R(2), text="Ordered departure of staff.")], {"UA": 2})
    storage.save_state(tmp_path, state)
    assert storage.load_state(tmp_path) == state
    prev = state
    signals = detect(prev, [adv("us", "UA", R(3))], {"UA": 3}, at=LATER)
    assert storage.append_changes(tmp_path, signals) == len(signals)
    assert storage.load_changes(tmp_path) == signals
    assert storage.load_state(tmp_path / "missing") == EMPTY_STATE


def test_feed_and_recent_by_country() -> None:
    old = detect(snapshot([adv("us", "UA", R(1))], {}), [adv("us", "UA", R(2))], {}, at=NOW)
    new = detect(
        snapshot([adv("us", "MX", R(1))], {}),
        [adv("us", "MX", R(2))],
        {},
        at=NOW + timedelta(days=40),
    )
    feed = feed_doc(old + new, built_at=LATER)["changes"]
    assert [c["country"] for c in feed] == ["MX", "UA"]
    recent = recent_by_country(old + new, now=NOW + timedelta(days=40))
    assert set(recent) == {"MX"}  # UA старше 30 дней


def test_fresh_week_counts_recent_non_low_signals() -> None:
    up = detect(snapshot([adv("us", "UA", R(1))], {}), [adv("us", "UA", R(2))], {}, at=NOW)
    down = detect(snapshot([adv("us", "MX", R(2))], {}), [adv("us", "MX", R(1))], {}, at=NOW)
    assert [str(s.strength) for s in up] != ["low"]
    assert [str(s.strength) for s in down] == ["low"]  # снижение — слабый сигнал, в счётчик не идёт
    assert fresh_week(up + down, now=NOW + timedelta(days=1)) == len(up)
    assert fresh_week(up + down, now=NOW + timedelta(days=8)) == 0


def test_canada_wording_change_is_not_a_signal() -> None:
    a = adv("ca", "FR", R(1), excerpt="Exercise caution. Health notice updated.")
    b = adv("ca", "FR", R(1), excerpt="Exercise caution. Entry requirements updated.")
    assert detect(snapshot([a], {}), [b], {}, at=LATER) == []


def test_new_detectors_do_not_fire_on_old_text(tmp_path: Path) -> None:
    from threatmap.core.changes import DETECTORS_VERSION, State

    a = adv("us", "YE", R(3), text="Depart immediately.")
    old = snapshot([a], {})
    # Снимок снят старыми детекторами, которые эту фразу не видели
    stale = State(
        advisories={k: replace(v, flags=()) for k, v in old.advisories.items()},
        consensus={},
        detectors=DETECTORS_VERSION - 1,
    )
    assert detect(stale, [a], {}, at=LATER) == []
    # Та же ситуация при той же версии — это настоящее появление фразы
    fresh = replace(stale, detectors=DETECTORS_VERSION)
    assert [s.kind for s in detect(fresh, [a], {}, at=LATER)] == [K.LEAVE_NOW]
    # Версия переживает запись и чтение; старые файлы без поля читаются как версия 1
    storage.save_state(tmp_path, fresh)
    assert storage.load_state(tmp_path).detectors == DETECTORS_VERSION


def test_new_parser_version_gives_no_level_signals(tmp_path: Path) -> None:
    # Снимок снят старым разбором немецкого МИДа: parsers пустой = версия 1
    old = replace(snapshot([adv("de", "CU", R(0)), adv("us", "CU", R(1))], {}), parsers={})
    now = [adv("de", "CU", R(2)), adv("us", "CU", R(2))]
    sigs = detect(old, now, {}, at=LATER)
    assert [(s.source, s.kind) for s in sigs] == [("us", K.LEVEL_UP)]  # de — правка парсера
    # Следующий запуск уже на новой версии — смена уровня de снова событие
    fresh = snapshot(now, {})
    again = detect(fresh, [adv("de", "CU", R(3))], {}, at=LATER)
    assert [(s.source, s.kind) for s in again] == [("de", K.LEVEL_UP)]
    storage.save_state(tmp_path, fresh)
    assert storage.load_state(tmp_path).parsers == fresh.parsers


def test_drop_blinks_hides_quick_return_only() -> None:
    high, low = [adv("de", "AE", R(2))], [adv("de", "AE", R(0))]
    down = detect(snapshot(high, {}), low, {}, at=NOW)
    back = detect(snapshot(low, {}), high, {}, at=NOW + timedelta(hours=1))
    late = detect(snapshot(low, {}), high, {}, at=NOW + timedelta(days=2))
    other = detect(snapshot([adv("us", "AE", R(0))], {}), [adv("us", "AE", R(2))], {}, at=NOW)
    assert drop_blinks([]) == []
    assert drop_blinks(down + back + other) == other  # чужой источник не трогаем
    assert drop_blinks(down + late) == down + late  # вернулся через два дня — это событие
    assert drop_blinks(down) == down


def test_consensus_up_ignored_when_sources_changed(tmp_path: Path) -> None:
    us, ca, tw = adv("us", "ET", R(2)), adv("ca", "ET", R(1)), adv("tw", "ET", R(3))
    storage.save_state(tmp_path, snapshot([us, ca], {"ET": 1}))
    prev = storage.load_state(tmp_path)
    assert detect(prev, [us, ca, tw], {"ET": 2}, at=LATER) == []  # Тайвань вернулся в таблицу
    # Тот же состав, но МИД сам повысил уровень — сигнал остаётся
    raised = detect(prev, [us, adv("ca", "ET", R(2))], {"ET": 2}, at=LATER)
    assert {s.kind for s in raised} == {K.LEVEL_UP, K.CONSENSUS_UP}
    # Снимок до появления поля coverage: проверять нечем, работаем как раньше
    old = replace(prev, coverage={})
    assert [s.kind for s in detect(old, [us, ca, tw], {"ET": 2}, at=LATER)] == [K.CONSENSUS_UP]
