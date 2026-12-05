// Воркер Trip or Skip: вебхук бота, API для Mini App, API для рассылки из GitHub Actions.
// Сам воркер сообщений не рассылает: на бесплатном тарифе у вызова только 50 подзапросов,
// поэтому рассылку делает шаг notify в collect.yml, а воркер отдаёт ему список получателей.

import { safeEqual, verifyInitData } from "./initdata.js";
import {
  CLICK_NAMES,
  PAID_CATS,
  botText,
  cleanName,
  countryLimit,
  isCountry,
  mapUrl,
  normalizeSettings,
  parseCommand,
  parseStoredSettings,
  pickLang,
} from "./logic.js";

// D1: не больше 100 параметров в запросе
const IN_CHUNK = 90;

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...headers },
  });
}

function cors(env) {
  return {
    "access-control-allow-origin": env.SITE_ORIGIN || "*",
    "access-control-allow-methods": "GET, POST, PUT, OPTIONS",
    "access-control-allow-headers": "authorization, content-type",
    "access-control-max-age": "86400",
    vary: "origin",
  };
}

async function readJson(request) {
  try {
    return await request.json();
  } catch {
    return null;
  }
}

function nowIso(now) {
  return new Date(now).toISOString();
}

// ---------- данные ----------

export async function ensureUser(db, chatId, lang, now) {
  // Язык обновляем при каждом входе: человек мог сменить язык Telegram или интерфейса карты
  await db
    .prepare(
      "INSERT INTO users (chat_id, lang, created_at) VALUES (?1, ?2, ?3) " +
        "ON CONFLICT (chat_id) DO UPDATE SET lang = excluded.lang",
    )
    .bind(chatId, lang, nowIso(now))
    .run();
  return db.prepare("SELECT * FROM users WHERE chat_id = ?1").bind(chatId).first();
}

async function listSubs(db, chatId) {
  const { results } = await db
    .prepare("SELECT country, name FROM subs WHERE chat_id = ?1 ORDER BY created_at, country")
    .bind(chatId)
    .all();
  return results || [];
}

function profile(user, subs) {
  return {
    plan: user.plan,
    limit: countryLimit(user.plan),
    subs,
    settings: parseStoredSettings(user.settings),
    paid_cats: PAID_CATS,
    blocked: Boolean(user.blocked),
    notify_me: Boolean(user.notify_me_at),
  };
}

// ---------- бот ----------

function reply(chatId, text, lang, siteUrl, country) {
  // Ответ в теле вебхука — Telegram сам выполнит sendMessage, токен и подзапрос не нужны
  return json({
    method: "sendMessage",
    chat_id: chatId,
    text,
    reply_markup: {
      inline_keyboard: [[{ text: botText(lang, "open"), web_app: { url: mapUrl(siteUrl, country) } }]],
    },
  });
}

export async function handleUpdate(update, env, now) {
  const db = env.DB;
  const member = update.my_chat_member;
  if (member && member.chat && member.chat.type === "private") {
    const status = member.new_chat_member && member.new_chat_member.status;
    const blocked = status === "kicked" ? 1 : 0;
    await db.prepare("UPDATE users SET blocked = ?1 WHERE chat_id = ?2").bind(blocked, member.chat.id).run();
    return json({ ok: true });
  }
  const msg = update.message;
  if (!msg || !msg.chat || msg.chat.type !== "private" || !msg.from) return json({ ok: true });
  const chatId = msg.chat.id;
  const command = parseCommand(msg.text);
  const known = await db.prepare("SELECT lang FROM users WHERE chat_id = ?1").bind(chatId).first();
  const lang = known ? known.lang : pickLang(msg.from.language_code);
  const site = env.SITE_URL;
  if (command && command.cmd === "start") {
    const user = await ensureUser(db, chatId, pickLang(msg.from.language_code), now);
    await db.prepare("UPDATE users SET blocked = 0 WHERE chat_id = ?1").bind(chatId).run();
    const country = command.arg.toUpperCase();
    return reply(chatId, botText(user.lang, "welcome"), user.lang, site, country);
  }
  if (command && command.cmd === "list") {
    const subs = await listSubs(db, chatId);
    const text = subs.length
      ? botText(lang, "list") + "\n" + subs.map((s) => "• " + (s.name || s.country)).join("\n")
      : botText(lang, "list_empty");
    return reply(chatId, text, lang, site, "");
  }
  if (command && command.cmd === "stop") {
    await db.prepare("DELETE FROM subs WHERE chat_id = ?1").bind(chatId).run();
    return reply(chatId, botText(lang, "stopped"), lang, site, "");
  }
  return reply(chatId, botText(lang, "help"), lang, site, "");
}

// ---------- Mini App ----------

async function handleApp(request, env, path, now) {
  const auth = request.headers.get("authorization") || "";
  const initData = auth.startsWith("tma ") ? auth.slice(4) : "";
  const session = await verifyInitData(initData, env.BOT_TOKEN, Math.floor(now / 1000));
  if (!session) return json({ error: "unauthorized" }, 401);
  const db = env.DB;
  const chatId = session.user.id;
  const body = request.method === "GET" ? {} : (await readJson(request)) || {};
  const lang = pickLang(body.lang || new URL(request.url).searchParams.get("lang") || session.user.language_code);
  const user = await ensureUser(db, chatId, lang, now);

  if (path === "/api/me" && request.method === "GET") {
    return json(profile(user, await listSubs(db, chatId)));
  }
  if (path === "/api/follow" && request.method === "POST") {
    const country = String(body.country || "").toUpperCase();
    if (!isCountry(country)) return json({ error: "bad_country" }, 400);
    const subs = await listSubs(db, chatId);
    const already = subs.some((s) => s.country === country);
    const limit = countryLimit(user.plan);
    if (!already && subs.length >= limit) return json({ error: "limit", limit, subs }, 409);
    // Mini App сообщает, что человек разрешил боту писать (requestWriteAccess): снимаем
    // отметку «заблокировал», поставленную рассылкой после ответа 403
    if (body.write_ok === true && user.blocked) {
      await db.prepare("UPDATE users SET blocked = 0 WHERE chat_id = ?1").bind(chatId).run();
      user.blocked = 0;
    }
    await db
      .prepare(
        "INSERT INTO subs (chat_id, country, name, created_at) VALUES (?1, ?2, ?3, ?4) " +
          "ON CONFLICT (chat_id, country) DO UPDATE SET name = excluded.name",
      )
      .bind(chatId, country, cleanName(body.name, country), nowIso(now))
      .run();
    return json(profile(user, await listSubs(db, chatId)));
  }
  if (path === "/api/unfollow" && request.method === "POST") {
    const country = String(body.country || "").toUpperCase();
    if (!isCountry(country)) return json({ error: "bad_country" }, 400);
    await db.prepare("DELETE FROM subs WHERE chat_id = ?1 AND country = ?2").bind(chatId, country).run();
    return json(profile(user, await listSubs(db, chatId)));
  }
  if (path === "/api/settings" && request.method === "PUT") {
    const settings = normalizeSettings(body.settings);
    await db.prepare("UPDATE users SET settings = ?1 WHERE chat_id = ?2").bind(JSON.stringify(settings), chatId).run();
    return json(profile({ ...user, settings: JSON.stringify(settings) }, await listSubs(db, chatId)));
  }
  if (path === "/api/click" && request.method === "POST") {
    const name = String(body.name || "");
    if (!CLICK_NAMES.includes(name)) return json({ error: "bad_name" }, 400);
    const day = nowIso(now).slice(0, 10);
    const stmts = [
      db
        .prepare("INSERT INTO counters (name, day, n) VALUES (?1, ?2, 1) ON CONFLICT (name, day) DO UPDATE SET n = n + 1")
        .bind(name, day),
      db
        .prepare(
          "INSERT INTO clicks (chat_id, name, first_at) VALUES (?1, ?2, ?3) " +
            "ON CONFLICT (chat_id, name) DO UPDATE SET n = n + 1",
        )
        .bind(chatId, name, nowIso(now)),
    ];
    if (name === "notify_me") {
      stmts.push(
        db.prepare("UPDATE users SET notify_me_at = COALESCE(notify_me_at, ?1) WHERE chat_id = ?2").bind(nowIso(now), chatId),
      );
    }
    await db.batch(stmts);
    return json({ ok: true });
  }
  return json({ error: "not_found" }, 404);
}

// ---------- для GitHub Actions ----------

export async function recipients(db, countries) {
  const wanted = [...new Set(countries.filter(isCountry))];
  const byChat = new Map();
  for (let i = 0; i < wanted.length; i += IN_CHUNK) {
    const part = wanted.slice(i, i + IN_CHUNK);
    const marks = part.map((_, j) => "?" + (j + 1)).join(", ");
    const { results } = await db
      .prepare(
        "SELECT s.chat_id, s.country, s.name, u.lang, u.plan, u.settings FROM subs s " +
          "JOIN users u ON u.chat_id = s.chat_id WHERE u.blocked = 0 AND s.country IN (" + marks + ")",
      )
      .bind(...part)
      .all();
    for (const r of results || []) {
      let item = byChat.get(r.chat_id);
      if (!item) {
        item = { chat_id: r.chat_id, lang: r.lang, plan: r.plan, settings: parseStoredSettings(r.settings), countries: {} };
        byChat.set(r.chat_id, item);
      }
      item.countries[r.country] = r.name || r.country;
    }
  }
  return [...byChat.values()];
}

async function stats(db) {
  const [users, subs, counters, uniques, notifyMe] = await db.batch([
    db.prepare("SELECT COUNT(*) AS n, SUM(blocked) AS blocked FROM users"),
    db.prepare("SELECT COUNT(*) AS n, COUNT(DISTINCT chat_id) AS users FROM subs"),
    db.prepare("SELECT name, day, n FROM counters ORDER BY day DESC LIMIT 120"),
    db.prepare("SELECT name, COUNT(*) AS users, SUM(n) AS clicks FROM clicks GROUP BY name"),
    db.prepare("SELECT COUNT(*) AS n FROM users WHERE notify_me_at IS NOT NULL"),
  ]);
  return {
    users: users.results[0],
    subs: subs.results[0],
    clicks: uniques.results,
    notify_me: notifyMe.results[0].n,
    by_day: counters.results,
  };
}

async function handleInternal(request, env, path) {
  const auth = request.headers.get("authorization") || "";
  if (!env.NOTIFY_TOKEN || !safeEqual(auth, "Bearer " + env.NOTIFY_TOKEN)) return json({ error: "unauthorized" }, 401);
  const db = env.DB;
  if (path === "/internal/recipients" && request.method === "POST") {
    const body = (await readJson(request)) || {};
    const countries = Array.isArray(body.countries) ? body.countries : [];
    return json({ recipients: await recipients(db, countries) });
  }
  if (path === "/internal/blocked" && request.method === "POST") {
    const body = (await readJson(request)) || {};
    const ids = (Array.isArray(body.chat_ids) ? body.chat_ids : []).filter(Number.isSafeInteger);
    if (ids.length) {
      await db.batch(ids.slice(0, 40).map((id) => db.prepare("UPDATE users SET blocked = 1 WHERE chat_id = ?1").bind(id)));
    }
    return json({ ok: true, updated: Math.min(ids.length, 40) });
  }
  if (path === "/internal/stats" && request.method === "GET") return json(await stats(db));
  return json({ error: "not_found" }, 404);
}

// ---------- вход ----------

export async function handle(request, env, now = Date.now()) {
  const url = new URL(request.url);
  const path = url.pathname;
  if (path === "/tg/webhook" && request.method === "POST") {
    const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
    if (!env.WEBHOOK_SECRET || !safeEqual(secret, env.WEBHOOK_SECRET)) return json({ error: "unauthorized" }, 401);
    const update = await readJson(request);
    return update ? handleUpdate(update, env, now) : json({ ok: true });
  }
  if (path.startsWith("/api/")) {
    const headers = cors(env);
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers });
    const res = await handleApp(request, env, path, now);
    for (const [k, v] of Object.entries(headers)) res.headers.set(k, v);
    return res;
  }
  if (path.startsWith("/internal/")) return handleInternal(request, env, path);
  if (path === "/") return json({ ok: true, service: "trip-or-skip" });
  return json({ error: "not_found" }, 404);
}

export default {
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch (err) {
      // Текст ошибки — в логи воркера, наружу не отдаём
      console.error(err && err.stack ? err.stack : String(err));
      return json({ error: "internal" }, 500);
    }
  },
};
