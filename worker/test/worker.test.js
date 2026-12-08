import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { test } from "node:test";

import { handle } from "../src/index.js";
import { verifyInitData } from "../src/initdata.js";
import { defaultSettings, normalizeSettings, parseCommand, pickLang, refFromStart } from "../src/logic.js";
import { fakeD1 } from "./fake-d1.js";

const BOT = "123456:TEST-token";
const NOW = Date.UTC(2026, 11, 5, 18, 0, 0);
const NOW_S = Math.floor(NOW / 1000);

// Подпись отдельной реализацией на node:crypto — воркер считает через WebCrypto
function sign(fields, token = BOT) {
  const check = Object.keys(fields).sort().map((k) => k + "=" + fields[k]).join("\n");
  const secret = createHmac("sha256", "WebAppData").update(token).digest();
  const hash = createHmac("sha256", secret).update(check).digest("hex");
  return new URLSearchParams({ ...fields, hash }).toString();
}

function initData(userId = 42, extra = {}) {
  return sign({
    auth_date: String(NOW_S - 60),
    query_id: "AAE",
    user: JSON.stringify({ id: userId, first_name: "Ана", language_code: "es" }),
    ...extra,
  });
}

function env() {
  return {
    DB: fakeD1(),
    BOT_TOKEN: BOT,
    NOTIFY_TOKEN: "n-secret",
    WEBHOOK_SECRET: "w-secret",
    SITE_URL: "https://aytistx.github.io/threat-map/",
    SITE_ORIGIN: "https://aytistx.github.io",
  };
}

function app(e, method, path, body, data = initData()) {
  const init = { method, headers: { authorization: "tma " + data, "content-type": "application/json" } };
  if (body !== undefined) init.body = JSON.stringify(body);
  return handle(new Request("https://w.example" + path, init), e, NOW);
}

function internal(e, method, path, body, token = "n-secret") {
  const init = { method, headers: { authorization: "Bearer " + token } };
  if (body !== undefined) init.body = JSON.stringify(body);
  return handle(new Request("https://w.example" + path, init), e, NOW);
}

function webhook(e, update, secret = "w-secret") {
  return handle(
    new Request("https://w.example/tg/webhook", {
      method: "POST",
      headers: { "x-telegram-bot-api-secret-token": secret },
      body: JSON.stringify(update),
    }),
    e,
    NOW,
  );
}

function message(text, id = 42, lang = "ru") {
  return { message: { chat: { id, type: "private" }, from: { id, language_code: lang }, text } };
}

// ---------- initData ----------

test("initData: верная подпись принимается", async () => {
  const s = await verifyInitData(initData(7, { start_param: "TR" }), BOT, NOW_S);
  assert.equal(s.user.id, 7);
  assert.equal(s.startParam, "TR");
});

test("initData: чужой токен, подмена поля, старая дата — отказ", async () => {
  assert.equal(await verifyInitData(initData(), "999:other", NOW_S), null);
  const forged = initData().replace("%22id%22%3A42", "%22id%22%3A43");
  assert.notEqual(forged, initData());
  assert.equal(await verifyInitData(forged, BOT, NOW_S), null);
  const old = sign({ auth_date: String(NOW_S - 2 * 86400), user: JSON.stringify({ id: 1 }) });
  assert.equal(await verifyInitData(old, BOT, NOW_S), null);
  assert.equal(await verifyInitData("", BOT, NOW_S), null);
  assert.equal(await verifyInitData("a=1", BOT, NOW_S), null);
});

// ---------- logic ----------

test("normalizeSettings: мусор отбрасывается, границы соблюдаются", () => {
  const s = normalizeSettings({
    cats: { urgent: false, wording: true, evil: true, level_up: "yes" },
    sources: ["us", "xx", "uk"],
    quiet: { on: true, from: 25, to: 7 },
    tz: 5000,
    extra: 1,
  });
  assert.equal(s.cats.urgent, false);
  assert.equal(s.cats.wording, true);
  assert.equal(s.cats.level_up, defaultSettings().cats.level_up);
  assert.equal("evil" in s.cats, false);
  assert.deepEqual(s.sources, ["us", "uk"]);
  assert.equal(s.quiet.from, 23);
  assert.equal(s.quiet.to, 7);
  assert.equal(s.tz, 0);
  assert.equal("extra" in s, false);
  assert.deepEqual(normalizeSettings(null), defaultSettings());
});

test("parseCommand и pickLang", () => {
  assert.deepEqual(parseCommand("/start TR"), { cmd: "start", arg: "TR" });
  assert.deepEqual(parseCommand("/list@triporskipbot"), { cmd: "list", arg: "" });
  assert.equal(parseCommand("привет"), null);
  assert.equal(pickLang("pt-br"), "en");
  assert.equal(pickLang("uk"), "uk");
});

// ---------- Mini App ----------

test("подписка: лимит 3 страны на бесплатном уровне", async () => {
  const e = env();
  for (const c of ["TR", "EG", "TH"]) {
    const r = await app(e, "POST", "/api/follow", { country: c, name: "País " + c });
    assert.equal(r.status, 200);
  }
  const again = await app(e, "POST", "/api/follow", { country: "TR", name: "Turquía" });
  assert.equal(again.status, 200, "повторная подписка на ту же страну не упирается в лимит");
  const over = await app(e, "POST", "/api/follow", { country: "IL" });
  assert.equal(over.status, 409);
  assert.equal((await over.json()).limit, 3);
  const un = await app(e, "POST", "/api/unfollow", { country: "EG" });
  const prof = await un.json();
  // Время в тесте одно и то же — порядок решает код страны
  assert.deepEqual(prof.subs.map((s) => s.country), ["TH", "TR"]);
  assert.equal(prof.subs[1].name, "Turquía");
  assert.equal((await app(e, "POST", "/api/follow", { country: "IL" })).status, 200);
});

test("Mini App: без подписи — 401, CORS-заголовки на месте", async () => {
  const e = env();
  const r = await app(e, "GET", "/api/me", undefined, "user=%7B%22id%22%3A1%7D&hash=00");
  assert.equal(r.status, 401);
  assert.equal(r.headers.get("access-control-allow-origin"), "https://aytistx.github.io");
  const pre = await handle(new Request("https://w.example/api/me", { method: "OPTIONS" }), e, NOW);
  assert.equal(pre.status, 204);
});

test("Mini App: /api/me создаёт пользователя с языком, настройки сохраняются нормализованными", async () => {
  const e = env();
  const me = await (await app(e, "GET", "/api/me")).json();
  assert.equal(me.plan, "free");
  assert.equal(me.limit, 3);
  assert.deepEqual(me.paid_cats, ["level_up", "level_down", "wording", "airspace", "disaster"]);
  assert.equal(e.DB.raw.prepare("SELECT lang FROM users").get().lang, "es");
  const r = await app(e, "PUT", "/api/settings", { settings: { cats: { urgent: false }, tz: 120 } });
  const s = (await r.json()).settings;
  assert.equal(s.cats.urgent, false);
  assert.equal(s.tz, 120);
  const again = await (await app(e, "GET", "/api/me")).json();
  assert.equal(again.settings.tz, 120);
});

test("счётчики спроса: нажатия по дням и уникальные пользователи", async () => {
  const e = env();
  await app(e, "POST", "/api/click", { name: "subscribe" });
  await app(e, "POST", "/api/click", { name: "subscribe" });
  await app(e, "POST", "/api/click", { name: "subscribe" }, initData(77));
  await app(e, "POST", "/api/click", { name: "notify_me" });
  assert.equal((await app(e, "POST", "/api/click", { name: "hack" })).status, 400);
  const st = await (await internal(e, "GET", "/internal/stats")).json();
  const sub = st.clicks.find((c) => c.name === "subscribe");
  assert.equal(sub.users, 2);
  assert.equal(sub.clicks, 3);
  assert.equal(st.notify_me, 1);
  assert.deepEqual(st.by_day.find((d) => d.name === "subscribe"), { name: "subscribe", day: "2026-12-05", n: 3 });
});

test("refFromStart: только метки из списка", () => {
  assert.equal(refFromStart("TR_seo"), "seo");
  assert.equal(refFromStart("seo"), "seo");
  assert.equal(refFromStart("TR"), null);
  assert.equal(refFromStart("tr"), null, "код страны строчными — не метка");
  assert.equal(refFromStart("TR_spam"), null);
  assert.equal(refFromStart("TR_SEO"), null);
  assert.equal(refFromStart(""), null);
  assert.equal(refFromStart(undefined), null);
});

test("метка источника: первый вход и подписки со страниц для поисковиков видны в статистике", async () => {
  const e = env();
  const seo = initData(42, { start_param: "TR_seo" });
  await app(e, "GET", "/api/me", undefined, seo);
  assert.equal((await app(e, "POST", "/api/follow", { country: "TR", name: "Turquía" }, seo)).status, 200);
  // Тот же человек позже открыл карту без метки: метку первого входа не теряем, новая подписка — без метки
  await app(e, "GET", "/api/me");
  await app(e, "POST", "/api/follow", { country: "EG", name: "Egipto" });
  // Старый пользователь пришёл со страницы: он не новый, но подписка засчитывается странице
  await app(e, "GET", "/api/me", undefined, initData(77));
  await app(e, "POST", "/api/follow", { country: "TH" }, initData(77, { start_param: "TH_seo" }));
  // Чужая метка не пишется
  await app(e, "POST", "/api/follow", { country: "IL" }, initData(88, { start_param: "IL_spam" }));
  assert.equal(e.DB.raw.prepare("SELECT ref FROM users WHERE chat_id = 42").get().ref, "seo");
  assert.equal(e.DB.raw.prepare("SELECT ref FROM users WHERE chat_id = 88").get().ref, null);
  const st = await (await internal(e, "GET", "/internal/stats")).json();
  assert.deepEqual(st.refs.users, [{ ref: "seo", users: 1 }]);
  assert.deepEqual(st.refs.subs, [{ ref: "seo", n: 2, users: 2 }]);
});

// ---------- для Actions ----------

test("internal: без токена — 401; получатели группируются по пользователю, заблокированные пропускаются", async () => {
  const e = env();
  assert.equal((await internal(e, "GET", "/internal/stats", undefined, "wrong")).status, 401);
  await app(e, "POST", "/api/follow", { country: "TR", name: "Turquía" });
  await app(e, "POST", "/api/follow", { country: "EG", name: "Egipto" });
  await app(e, "POST", "/api/follow", { country: "TR", name: "Türkiye" }, initData(55));
  await app(e, "POST", "/api/follow", { country: "TR" }, initData(66));
  await internal(e, "POST", "/internal/blocked", { chat_ids: [66, "x"] });
  const r = await (await internal(e, "POST", "/internal/recipients", { countries: ["TR", "EG", "bad"] })).json();
  const byId = Object.fromEntries(r.recipients.map((x) => [x.chat_id, x]));
  assert.deepEqual(Object.keys(byId).sort(), ["42", "55"]);
  assert.deepEqual(byId[42].countries, { TR: "Turquía", EG: "Egipto" });
  assert.equal(byId[42].lang, "es");
  assert.equal(byId[42].settings.cats.urgent, true);
});

test("internal: больше 90 стран — запрос режется на части", async () => {
  const e = env();
  await app(e, "POST", "/api/follow", { country: "ZW" });
  const many = [];
  for (let a = 65; a < 91; a++) for (let b = 65; b < 70; b++) many.push(String.fromCharCode(a, b));
  many.push("ZW");
  const r = await (await internal(e, "POST", "/internal/recipients", { countries: many })).json();
  assert.equal(r.recipients.length, 1);
});

test("разрешение писать снимает отметку blocked", async () => {
  const e = env();
  await app(e, "POST", "/api/follow", { country: "TR" });
  await internal(e, "POST", "/internal/blocked", { chat_ids: [42] });
  await app(e, "POST", "/api/follow", { country: "EG", write_ok: true });
  assert.equal(e.DB.raw.prepare("SELECT blocked FROM users WHERE chat_id = 42").get().blocked, 0);
});

// ---------- бот ----------

test("вебхук: без секрета — 401; /start отвечает кнопкой карты с нужной страной", async () => {
  const e = env();
  assert.equal((await webhook(e, message("/start"), "nope")).status, 401);
  const r = await (await webhook(e, message("/start TR", 42, "uk"))).json();
  assert.equal(r.method, "sendMessage");
  assert.equal(r.chat_id, 42);
  assert.match(r.text, /Trip or Skip/);
  assert.match(r.text, /Стежити/);
  assert.equal(r.reply_markup.inline_keyboard[0][0].web_app.url, "https://aytistx.github.io/threat-map/#country=TR");
  const bad = await (await webhook(e, message("/start <script>"))).json();
  assert.equal(bad.reply_markup.inline_keyboard[0][0].web_app.url, "https://aytistx.github.io/threat-map/");
});

test("вебхук: /list, /stop, блокировка бота и возврат", async () => {
  const e = env();
  await app(e, "POST", "/api/follow", { country: "TR", name: "Turquía" });
  const list = await (await webhook(e, message("/list"))).json();
  assert.match(list.text, /Turquía/);
  await webhook(e, { my_chat_member: { chat: { id: 42, type: "private" }, new_chat_member: { status: "kicked" } } });
  assert.equal(e.DB.raw.prepare("SELECT blocked FROM users WHERE chat_id = 42").get().blocked, 1);
  await webhook(e, message("/start"));
  assert.equal(e.DB.raw.prepare("SELECT blocked FROM users WHERE chat_id = 42").get().blocked, 0);
  const stop = await (await webhook(e, message("/stop"))).json();
  assert.match(stop.text, /Listo|Готово|Done/);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM subs").get().n, 0);
  // В группе на /start — только подсказка текстом (web_app-кнопки там не работают), прочее молча
  const group = await (await webhook(e, { message: { chat: { id: -1, type: "group" }, from: { id: 1 }, text: "/start" } })).json();
  assert.equal(group.chat_id, -1);
  assert.equal(group.reply_markup, undefined);
  const chatter = await (await webhook(e, { message: { chat: { id: -1, type: "group" }, from: { id: 1 }, text: "привет" } })).json();
  assert.deepEqual(chatter, { ok: true });
});
