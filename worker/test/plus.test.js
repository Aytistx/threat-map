import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { test } from "node:test";

import { handle } from "../src/index.js";
import { cleanPlace, effectivePlan, validateTrip } from "../src/logic.js";
import { fakeD1 } from "./fake-d1.js";

const BOT = "123456:TEST-token";
const NOW = Date.UTC(2026, 11, 5, 18, 0, 0);
const DAY = 86400 * 1000;

function sign(fields) {
  const check = Object.keys(fields).sort().map((k) => k + "=" + fields[k]).join("\n");
  const secret = createHmac("sha256", "WebAppData").update(BOT).digest();
  const hash = createHmac("sha256", secret).update(check).digest("hex");
  return new URLSearchParams({ ...fields, hash }).toString();
}

function initData(id) {
  return sign({ auth_date: String(Math.floor(NOW / 1000) - 60), user: JSON.stringify({ id, language_code: "ru" }) });
}

function env(extra = {}) {
  return {
    DB: fakeD1(),
    BOT_TOKEN: BOT,
    NOTIFY_TOKEN: "n",
    WEBHOOK_SECRET: "w",
    SITE_URL: "https://s.test/",
    SITE_ORIGIN: "https://s.test",
    PLUS_CHAT_IDS: "7",
    ...extra,
  };
}

function app(e, method, path, body, id = 7, now = NOW) {
  const init = { method, headers: { authorization: "tma " + initData(id) } };
  if (body !== undefined) init.body = JSON.stringify(body);
  return handle(new Request("https://w.test" + path, init), e, now);
}

function internal(e, method, path, body, now = NOW) {
  const init = { method, headers: { authorization: "Bearer n" } };
  if (body !== undefined) init.body = JSON.stringify(body);
  return handle(new Request("https://w.test" + path, init), e, now);
}

function webhook(e, update, now = NOW) {
  return handle(
    new Request("https://w.test/tg/webhook", {
      method: "POST",
      headers: { "x-telegram-bot-api-secret-token": "w" },
      body: JSON.stringify(update),
    }),
    e,
    now,
  );
}

// ---------- logic ----------

test("effectivePlan: вручную, оплачено до даты, список PLUS_CHAT_IDS", () => {
  assert.equal(effectivePlan({ chat_id: 1, plan: "plus" }, {}, NOW), "plus");
  assert.equal(effectivePlan({ chat_id: 1, plan: "free", plus_until: new Date(NOW + DAY).toISOString() }, {}, NOW), "plus");
  assert.equal(effectivePlan({ chat_id: 1, plan: "free", plus_until: new Date(NOW - DAY).toISOString() }, {}, NOW), "free");
  assert.equal(effectivePlan({ chat_id: 7, plan: "free" }, { PLUS_CHAT_IDS: "5, 7" }, NOW), "plus");
  assert.equal(effectivePlan({ chat_id: 77, plan: "free" }, { PLUS_CHAT_IDS: "7" }, NOW), "free");
});

test("validateTrip и cleanPlace", () => {
  const ok = validateTrip({ countries: { TR: "Турция", xx: "?" }, start: "2026-12-10", end: "2026-12-20" }, "2026-12-05");
  assert.deepEqual(ok, { countries: { TR: "Турция" }, start: "2026-12-10", end: "2026-12-20" });
  assert.equal(validateTrip({ countries: {}, start: "2026-12-10", end: "2026-12-20" }, "2026-12-05").error, "bad_countries");
  assert.equal(validateTrip({ countries: { TR: "" }, start: "2026-12-20", end: "2026-12-10" }, "2026-12-05").error, "bad_dates");
  assert.equal(validateTrip({ countries: { TR: "" }, start: "2026-02-30", end: "2026-03-01" }, "2026-01-05").error, "bad_dates");
  assert.equal(validateTrip({ countries: { TR: "" }, start: "2026-11-01", end: "2026-11-10" }, "2026-12-05").error, "past");
  assert.equal(validateTrip({ countries: { TR: "" }, start: "2026-12-10", end: "2027-06-10" }, "2026-12-05").error, "too_long");
  assert.equal(cleanPlace("  Antalya "), "Antalya");
  assert.equal(cleanPlace("Шарм-эль-Шейх"), "Шарм-эль-Шейх");
  assert.equal(cleanPlace("<b>"), "");
  assert.equal(cleanPlace("A"), "");
});

// ---------- Mini App ----------

test("бесплатный пользователь получает 402 на функциях Plus", async () => {
  const e = env();
  const trip = await app(e, "POST", "/api/trips", { countries: { TR: "Турция" }, start: "2026-12-10", end: "2026-12-12" }, 5);
  assert.equal(trip.status, 402);
  assert.equal((await trip.json()).feature, "trip");
  assert.equal((await app(e, "POST", "/api/places", { country: "TR", place: "Antalya" }, 5)).status, 402);
  assert.equal((await app(e, "POST", "/api/groups/code", {}, 5)).status, 402);
  const me = await (await app(e, "GET", "/api/me", undefined, 5)).json();
  assert.equal(me.plan, "free");
  assert.equal(me.payments.enabled, false);
});

test("Plus: лимит стран 100, поездки, районы, удаление", async () => {
  const e = env();
  for (const c of ["TR", "EG", "TH", "IL"]) assert.equal((await app(e, "POST", "/api/follow", { country: c })).status, 200);
  const t = await app(e, "POST", "/api/trips", { countries: { TR: "Турция", EG: "Египет" }, start: "2026-12-10", end: "2026-12-20" });
  const me = await t.json();
  assert.equal(me.plan, "plus");
  assert.equal(me.limit, 100);
  assert.deepEqual(me.trips[0].countries, { TR: "Турция", EG: "Египет" });
  assert.equal((await app(e, "POST", "/api/trips", { countries: { TR: "" }, start: "2026-01-01", end: "2026-01-02" })).status, 400);
  assert.equal((await app(e, "POST", "/api/places", { country: "MX", place: "Cancun" })).status, 400, "страна не в подписках");
  const p = await (await app(e, "POST", "/api/places", { country: "TR", place: "Antalya" })).json();
  assert.deepEqual(p.places, [{ country: "TR", place: "Antalya", last_level: null }]);
  await app(e, "POST", "/api/unfollow", { country: "TR" });
  const after = await (await app(e, "GET", "/api/me")).json();
  assert.deepEqual(after.places, [], "отписка от страны убирает её районы");
  await app(e, "POST", "/api/trips/delete", { id: me.trips[0].id });
  assert.deepEqual((await (await app(e, "GET", "/api/me")).json()).trips, []);
});

test("настройки: недельная сводка и категория disaster сохраняются", async () => {
  const e = env();
  const r = await (await app(e, "PUT", "/api/settings", { settings: { weekly: true, cats: { disaster: true } } })).json();
  assert.equal(r.settings.weekly, true);
  assert.equal(r.settings.cats.disaster, true);
});

// ---------- группы ----------

test("группа: код из Mini App, /connect в группе, выход бота из группы", async () => {
  const e = env();
  const { code } = await (await app(e, "POST", "/api/groups/code", {})).json();
  assert.match(code, /^[A-Z2-9]{8}$/);
  const group = { id: -100500, type: "supergroup", title: "Семья" };
  const bad = await (await webhook(e, { message: { chat: group, from: { id: 9 }, text: "/connect WRONG" } })).json();
  assert.match(bad.text, /неверный|invalid/i);
  const okRes = await (await webhook(e, { message: { chat: group, from: { id: 9 }, text: "/connect@triporskipbot " + code.toLowerCase() } })).json();
  assert.match(okRes.text, /Готово/);
  const me = await (await app(e, "GET", "/api/me")).json();
  assert.deepEqual(me.groups, [{ group_id: -100500, title: "Семья" }]);
  const reuse = await (await webhook(e, { message: { chat: { ...group, id: -2 }, from: { id: 9 }, text: "/connect " + code } })).json();
  assert.match(reuse.text, /неверный|invalid/i, "код одноразовый");
  await webhook(e, { my_chat_member: { chat: group, new_chat_member: { status: "left" } } });
  assert.deepEqual((await (await app(e, "GET", "/api/me")).json()).groups, []);
});

test("группа: просроченный код не работает, миграция в супергруппу меняет id", async () => {
  const e = env();
  const { code } = await (await app(e, "POST", "/api/groups/code", {})).json();
  const late = await (await webhook(e, { message: { chat: { id: -5, type: "group" }, from: { id: 9 }, text: "/connect " + code } }, NOW + 31 * 60 * 1000)).json();
  assert.match(late.text, /неверный|invalid/i);
  const { code: c2 } = await (await app(e, "POST", "/api/groups/code", {})).json();
  await webhook(e, { message: { chat: { id: -5, type: "group", title: "G" }, from: { id: 9 }, text: "/connect " + c2 } });
  await webhook(e, { message: { chat: { id: -5, type: "group" }, from: { id: 9 }, migrate_to_chat_id: -1005 } });
  assert.deepEqual((await (await app(e, "GET", "/api/me")).json()).groups.map((g) => g.group_id), [-1005]);
});

// ---------- для рассылки ----------

test("recipients: поездка добавляет страну Plus-пользователю только на её даты, группы прикладываются", async () => {
  const e = env();
  await app(e, "POST", "/api/trips", { countries: { MX: "Мексика" }, start: "2026-12-05", end: "2026-12-08" });
  const { code } = await (await app(e, "POST", "/api/groups/code", {})).json();
  await webhook(e, { message: { chat: { id: -9, type: "group", title: "G" }, from: { id: 9 }, text: "/connect " + code } });
  const r = await (await internal(e, "POST", "/internal/recipients", { countries: ["MX"] })).json();
  assert.equal(r.recipients.length, 1);
  assert.deepEqual(r.recipients[0].countries, { MX: "Мексика" });
  assert.deepEqual(r.recipients[0].trip_countries, ["MX"]);
  assert.deepEqual(r.recipients[0].groups, [-9]);
  const later = await (await internal(e, "POST", "/internal/recipients", { countries: ["MX"] }, NOW + 10 * DAY)).json();
  assert.equal(later.recipients.length, 0);
});

test("trips_due: сводка за 3 дня до вылета, один раз; закончившиеся поездки удаляются", async () => {
  const e = env();
  await app(e, "POST", "/api/trips", { countries: { TR: "Турция" }, start: "2026-12-07", end: "2026-12-09" });
  await app(e, "POST", "/api/trips", { countries: { EG: "Египет" }, start: "2026-12-20", end: "2026-12-25" });
  const due = await (await internal(e, "POST", "/internal/trips_due", {})).json();
  assert.deepEqual(due.trips.map((t) => Object.keys(t.countries)[0]), ["TR"]);
  await internal(e, "POST", "/internal/trips_sent", { ids: [due.trips[0].id] });
  assert.equal((await (await internal(e, "POST", "/internal/trips_due", {})).json()).trips.length, 0);
  await internal(e, "POST", "/internal/trips_due", {}, NOW + 30 * DAY);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM trips").get().n, 0);
});

test("places и places_update; weekly_due только с включённой сводкой и раз в неделю", async () => {
  const e = env();
  await app(e, "POST", "/api/follow", { country: "TR", name: "Турция" });
  await app(e, "POST", "/api/places", { country: "TR", place: "Antalya" });
  const pl = await (await internal(e, "GET", "/internal/places")).json();
  assert.deepEqual(pl.users[0].places, [{ country: "TR", name: "Турция", place: "Antalya", last_level: null }]);
  await internal(e, "POST", "/internal/places_update", { items: [{ chat_id: 7, country: "TR", place: "Antalya", level: 2 }] });
  assert.equal((await (await internal(e, "GET", "/internal/places")).json()).users[0].places[0].last_level, 2);

  assert.equal((await (await internal(e, "POST", "/internal/weekly_due", {})).json()).users.length, 0);
  await app(e, "PUT", "/api/settings", { settings: { weekly: true } });
  const w = await (await internal(e, "POST", "/internal/weekly_due", {})).json();
  assert.deepEqual(w.users[0].countries, { TR: "Турция" });
  await internal(e, "POST", "/internal/weekly_sent", { chat_ids: [7] });
  assert.equal((await (await internal(e, "POST", "/internal/weekly_due", {}, NOW + 3 * DAY)).json()).users.length, 0);
  assert.equal((await (await internal(e, "POST", "/internal/weekly_due", {}, NOW + 7 * DAY)).json()).users.length, 1);
});

// ---------- оплата Stars ----------

test("оплата выключена по умолчанию: счёт не создаётся, pre_checkout отклоняется", async () => {
  const e = env();
  assert.equal((await app(e, "POST", "/api/invoice", {}, 5)).status, 404);
  const r = await (await webhook(e, { pre_checkout_query: { id: "q1", from: { id: 5 }, currency: "XTR", total_amount: 250, invoice_payload: "plus:5" } })).json();
  assert.equal(r.method, "answerPreCheckoutQuery");
  assert.equal(r.ok, false);
});

test("оплата включена: pre_checkout проверяет сумму и плательщика, успешная оплата продлевает Plus", async () => {
  const e = env({ PAYMENTS_ENABLED: "1", PLUS_PRICE_STARS: "300", PLUS_CHAT_IDS: "" });
  const q = { id: "q", from: { id: 5 }, currency: "XTR", total_amount: 300, invoice_payload: "plus:5" };
  assert.equal((await (await webhook(e, { pre_checkout_query: q })).json()).ok, true);
  assert.equal((await (await webhook(e, { pre_checkout_query: { ...q, total_amount: 1 } })).json()).ok, false);
  assert.equal((await (await webhook(e, { pre_checkout_query: { ...q, invoice_payload: "plus:6" } })).json()).ok, false);
  const pay = { telegram_payment_charge_id: "ch1", total_amount: 300, currency: "XTR" };
  const msg = { message: { chat: { id: 5, type: "private" }, from: { id: 5, language_code: "ru" }, successful_payment: pay } };
  const thanks = await (await webhook(e, msg)).json();
  assert.match(thanks.text, /2027-01-04/);
  const me = await (await app(e, "GET", "/api/me", undefined, 5)).json();
  assert.equal(me.plan, "plus");
  // Повтор того же уведомления Telegram не продлевает Plus второй раз
  await webhook(e, msg);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM payments").get().n, 1);
  assert.match(e.DB.raw.prepare("SELECT plus_until FROM users WHERE chat_id = 5").get().plus_until, /^2027-01-04/);
  const st = await (await internal(e, "GET", "/internal/stats")).json();
  assert.equal(st.payments.stars, 300);
  assert.equal(st.plus_users, 1);
});

test("клики gate_* считаются отдельно", async () => {
  const e = env();
  await app(e, "POST", "/api/click", { name: "gate_trip" }, 5);
  const st = await (await internal(e, "GET", "/internal/stats")).json();
  assert.equal(st.clicks.find((c) => c.name === "gate_trip").users, 1);
});
