// Воркер Trip or Skip: вебхук бота, API для Mini App, API для рассылки из GitHub Actions.
// Сам воркер сообщений не рассылает: на бесплатном тарифе у вызова только 50 подзапросов,
// поэтому рассылку делает шаг notify в collect.yml, а воркер отдаёт ему списки получателей.

import { safeEqual, verifyInitData } from "./initdata.js";
import {
  CLICK_NAMES,
  PAID_CATS,
  PLUS_DAYS,
  PLUS_LIMITS,
  addDays,
  botText,
  cleanName,
  cleanPlace,
  countryLimit,
  effectivePlan,
  isCountry,
  mapUrl,
  normalizeSettings,
  parseCommand,
  parseStoredSettings,
  pickLang,
  refFromStart,
  validateTrip,
} from "./logic.js";

// D1: не больше 100 параметров в запросе
const IN_CHUNK = 90;
// Сколько операций принимаем за один внутренний вызов: у бесплатного воркера 50 запросов к D1
const MAX_BATCH = 40;
const CODE_TTL_MS = 30 * 60 * 1000;
const DAY_MS = 86400 * 1000;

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

function today(now) {
  return nowIso(now).slice(0, 10);
}

function parseObj(text) {
  try {
    const v = JSON.parse(text || "{}");
    return v && typeof v === "object" ? v : {};
  } catch {
    return {};
  }
}

function paymentsEnabled(env) {
  return env.PAYMENTS_ENABLED === "1";
}

function plusStars(env) {
  const n = Number(env.PLUS_PRICE_STARS);
  return Number.isInteger(n) && n > 0 ? n : 250;
}

// ---------- данные ----------

export async function ensureUser(db, chatId, lang, now, ref = null) {
  // Язык обновляем при каждом входе: человек мог сменить язык Telegram или интерфейса карты.
  // Метка источника — только при первом входе, повторные заходы её не переписывают
  await db
    .prepare(
      "INSERT INTO users (chat_id, lang, created_at, ref) VALUES (?1, ?2, ?3, ?4) " +
        "ON CONFLICT (chat_id) DO UPDATE SET lang = excluded.lang",
    )
    .bind(chatId, lang, nowIso(now), ref)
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

async function loadExtras(db, chatId) {
  const [subs, trips, places, groups] = await db.batch([
    db.prepare("SELECT country, name FROM subs WHERE chat_id = ?1 ORDER BY created_at, country").bind(chatId),
    db.prepare("SELECT id, countries, start_day, end_day FROM trips WHERE chat_id = ?1 ORDER BY start_day, id").bind(chatId),
    db.prepare("SELECT country, place, last_level FROM places WHERE chat_id = ?1 ORDER BY created_at, place").bind(chatId),
    db.prepare("SELECT group_id, title FROM chat_groups WHERE chat_id = ?1 ORDER BY created_at").bind(chatId),
  ]);
  return {
    subs: subs.results || [],
    trips: (trips.results || []).map((t) => ({
      id: t.id,
      countries: parseObj(t.countries),
      start: t.start_day,
      end: t.end_day,
    })),
    places: places.results || [],
    groups: groups.results || [],
  };
}

function profile(user, extras, env, now) {
  const plan = effectivePlan(user, env, now);
  return {
    plan,
    plus_until: user.plus_until || null,
    limit: countryLimit(plan),
    limits: PLUS_LIMITS,
    ...extras,
    settings: parseStoredSettings(user.settings),
    paid_cats: PAID_CATS,
    blocked: Boolean(user.blocked),
    notify_me: Boolean(user.notify_me_at),
    payments: { enabled: paymentsEnabled(env), stars: plusStars(env), days: PLUS_DAYS },
  };
}

async function freshProfile(db, chatId, env, now) {
  const user = await db.prepare("SELECT * FROM users WHERE chat_id = ?1").bind(chatId).first();
  return profile(user, await loadExtras(db, chatId), env, now);
}

function randomCode() {
  // Без похожих символов (0/O, 1/I/L) — код переписывают руками
  const alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
  const bytes = crypto.getRandomValues(new Uint8Array(8));
  return Array.from(bytes, (b) => alphabet[b % alphabet.length]).join("");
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

function plainReply(chatId, text) {
  // В группах кнопка web_app не работает — только текст
  return json({ method: "sendMessage", chat_id: chatId, text });
}

async function handleGroup(msg, env, now) {
  const db = env.DB;
  const groupId = msg.chat.id;
  if (msg.migrate_to_chat_id) {
    // Группа стала супергруппой — у неё новый id, иначе рассылка в неё начнёт падать
    await db.prepare("UPDATE chat_groups SET group_id = ?1 WHERE group_id = ?2").bind(msg.migrate_to_chat_id, groupId).run();
    return json({ ok: true });
  }
  const command = parseCommand(msg.text);
  // Остальные сообщения группы не трогаем: бот не должен в ней шуметь
  if (!command || !["connect", "start", "help"].includes(command.cmd)) return json({ ok: true });
  const lang = pickLang(msg.from && msg.from.language_code);
  if (command.cmd !== "connect") return plainReply(groupId, botText(lang, "group_help"));
  const code = command.arg.toUpperCase();
  const row = code ? await db.prepare("SELECT chat_id, expires_at FROM link_codes WHERE code = ?1").bind(code).first() : null;
  if (!row || Date.parse(row.expires_at) < now) return plainReply(groupId, botText(lang, "group_bad_code"));
  const owner = await db.prepare("SELECT * FROM users WHERE chat_id = ?1").bind(row.chat_id).first();
  if (effectivePlan(owner, env, now) !== "plus") return plainReply(groupId, botText(lang, "group_bad_code"));
  const title = cleanName(msg.chat.title, "").slice(0, 60);
  await db.batch([
    db
      .prepare(
        "INSERT INTO chat_groups (chat_id, group_id, title, created_at) VALUES (?1, ?2, ?3, ?4) " +
          "ON CONFLICT (chat_id, group_id) DO UPDATE SET title = excluded.title",
      )
      .bind(row.chat_id, groupId, title, nowIso(now)),
    db.prepare("DELETE FROM link_codes WHERE code = ?1").bind(code),
  ]);
  return plainReply(groupId, botText(owner.lang, "group_connected"));
}

async function handlePayment(msg, env, now) {
  const db = env.DB;
  const pay = msg.successful_payment;
  const chatId = msg.chat.id;
  const user = await ensureUser(db, chatId, pickLang(msg.from.language_code), now);
  // Продление от большей из дат: оплата до окончания текущего периода не сгорает
  const base = Math.max(now, user.plus_until ? Date.parse(user.plus_until) : 0);
  const fromTelegram = Number(pay.subscription_expiration_date) * 1000;
  const until = nowIso(Number.isFinite(fromTelegram) && fromTelegram > now ? fromTelegram : base + PLUS_DAYS * DAY_MS);
  const inserted = await db
    .prepare(
      "INSERT INTO payments (charge_id, chat_id, stars, plus_until, created_at) VALUES (?1, ?2, ?3, ?4, ?5) " +
        "ON CONFLICT (charge_id) DO NOTHING",
    )
    .bind(String(pay.telegram_payment_charge_id), chatId, Number(pay.total_amount) || 0, until, nowIso(now))
    .run();
  // Telegram может прислать то же уведомление повторно — продлеваем только по новому платежу
  if (!inserted.meta || inserted.meta.changes > 0) {
    await db.prepare("UPDATE users SET plus_until = ?1, blocked = 0 WHERE chat_id = ?2").bind(until, chatId).run();
  }
  return reply(chatId, botText(user.lang, "paid_thanks", { date: until.slice(0, 10) }), user.lang, env.SITE_URL, "");
}

function answerPreCheckout(q, env) {
  // Ответить нужно за 10 секунд — отвечаем прямо в теле вебхука
  const ok =
    paymentsEnabled(env) &&
    q.currency === "XTR" &&
    q.total_amount === plusStars(env) &&
    String(q.invoice_payload || "") === "plus:" + q.from.id;
  const res = { method: "answerPreCheckoutQuery", pre_checkout_query_id: q.id, ok };
  if (!ok) res.error_message = "Plus is not available right now";
  return json(res);
}

export async function handleUpdate(update, env, now) {
  const db = env.DB;
  if (update.pre_checkout_query) return answerPreCheckout(update.pre_checkout_query, env);
  const member = update.my_chat_member;
  if (member && member.chat) {
    const status = member.new_chat_member && member.new_chat_member.status;
    if (member.chat.type === "private") {
      const blocked = status === "kicked" ? 1 : 0;
      await db.prepare("UPDATE users SET blocked = ?1 WHERE chat_id = ?2").bind(blocked, member.chat.id).run();
    } else if (status === "left" || status === "kicked") {
      await db.prepare("DELETE FROM chat_groups WHERE group_id = ?1").bind(member.chat.id).run();
    }
    return json({ ok: true });
  }
  const msg = update.message;
  if (!msg || !msg.chat || !msg.from) return json({ ok: true });
  if (msg.chat.type === "group" || msg.chat.type === "supergroup") return handleGroup(msg, env, now);
  if (msg.chat.type !== "private") return json({ ok: true });
  if (msg.successful_payment) return handlePayment(msg, env, now);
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
    await db.batch([
      db.prepare("DELETE FROM subs WHERE chat_id = ?1").bind(chatId),
      db.prepare("DELETE FROM places WHERE chat_id = ?1").bind(chatId),
      db.prepare("DELETE FROM trips WHERE chat_id = ?1").bind(chatId),
    ]);
    return reply(chatId, botText(lang, "stopped"), lang, site, "");
  }
  if (command && command.cmd === "connect") return reply(chatId, botText(lang, "group_private_only"), lang, site, "");
  return reply(chatId, botText(lang, "help"), lang, site, "");
}

// ---------- Mini App ----------

function needPlus(feature) {
  return json({ error: "plus", feature }, 402);
}

async function createInvoice(env, chatId, lang) {
  const titles = { en: "Trip or Skip Plus", es: "Trip or Skip Plus", ru: "Trip or Skip Plus", uk: "Trip or Skip Plus" };
  const descr = {
    en: "Unlimited countries, every level change, trip mode, regions and cities, weekly summary, group alerts — for 30 days.",
    es: "Países sin límite, cada cambio de nivel, modo viaje, regiones y ciudades, resumen semanal, alertas en grupo — 30 días.",
    ru: "Без лимита стран, все смены уровня, режим поездки, районы и города, недельная сводка, уведомления в группу — на 30 дней.",
    uk: "Без ліміту країн, усі зміни рівня, режим подорожі, райони й міста, тижневе зведення, сповіщення в групу — на 30 днів.",
  };
  const res = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/createInvoiceLink`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      title: titles[lang] || titles.en,
      description: descr[lang] || descr.en,
      payload: "plus:" + chatId,
      currency: "XTR", // Telegram Stars: provider_token не нужен
      prices: [{ label: "Plus", amount: plusStars(env) }],
      subscription_period: PLUS_DAYS * 86400,
    }),
  });
  const data = await res.json();
  return data && data.ok ? data.result : null;
}

async function handleApp(request, env, path, now) {
  const auth = request.headers.get("authorization") || "";
  const initData = auth.startsWith("tma ") ? auth.slice(4) : "";
  const session = await verifyInitData(initData, env.BOT_TOKEN, Math.floor(now / 1000));
  if (!session) return json({ error: "unauthorized" }, 401);
  const db = env.DB;
  const chatId = session.user.id;
  const method = request.method;
  const body = method === "GET" ? {} : (await readJson(request)) || {};
  const lang = pickLang(body.lang || new URL(request.url).searchParams.get("lang") || session.user.language_code);
  const ref = refFromStart(session.startParam);
  const user = await ensureUser(db, chatId, lang, now, ref);
  const plan = effectivePlan(user, env, now);
  const ok = async () => json(await freshProfile(db, chatId, env, now));

  if (path === "/api/me" && method === "GET") return ok();

  if (path === "/api/follow" && method === "POST") {
    const country = String(body.country || "").toUpperCase();
    if (!isCountry(country)) return json({ error: "bad_country" }, 400);
    const subs = await listSubs(db, chatId);
    const already = subs.some((s) => s.country === country);
    const limit = countryLimit(plan);
    if (!already && subs.length >= limit) return json({ error: "limit", limit, subs }, 409);
    // Mini App сообщает, что человек разрешил боту писать (requestWriteAccess): снимаем
    // отметку «заблокировал», поставленную рассылкой после ответа 403
    if (body.write_ok === true && user.blocked) {
      await db.prepare("UPDATE users SET blocked = 0 WHERE chat_id = ?1").bind(chatId).run();
    }
    await db
      .prepare(
        "INSERT INTO subs (chat_id, country, name, created_at, ref) VALUES (?1, ?2, ?3, ?4, ?5) " +
          "ON CONFLICT (chat_id, country) DO UPDATE SET name = excluded.name",
      )
      .bind(chatId, country, cleanName(body.name, country), nowIso(now), ref)
      .run();
    return ok();
  }
  if (path === "/api/unfollow" && method === "POST") {
    const country = String(body.country || "").toUpperCase();
    if (!isCountry(country)) return json({ error: "bad_country" }, 400);
    await db.batch([
      db.prepare("DELETE FROM subs WHERE chat_id = ?1 AND country = ?2").bind(chatId, country),
      // Районы страны без подписки на неё бессмысленны
      db.prepare("DELETE FROM places WHERE chat_id = ?1 AND country = ?2").bind(chatId, country),
    ]);
    return ok();
  }
  if (path === "/api/settings" && method === "PUT") {
    const settings = normalizeSettings(body.settings);
    await db.prepare("UPDATE users SET settings = ?1 WHERE chat_id = ?2").bind(JSON.stringify(settings), chatId).run();
    return ok();
  }
  if (path === "/api/click" && method === "POST") {
    const name = String(body.name || "");
    if (!CLICK_NAMES.includes(name)) return json({ error: "bad_name" }, 400);
    const stmts = [
      db
        .prepare("INSERT INTO counters (name, day, n) VALUES (?1, ?2, 1) ON CONFLICT (name, day) DO UPDATE SET n = n + 1")
        .bind(name, today(now)),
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

  // --- Plus ---
  if (path === "/api/trips" && method === "POST") {
    if (plan !== "plus") return needPlus("trip");
    const trip = validateTrip(body, today(now));
    if (trip.error) return json({ error: trip.error }, 400);
    const n = await db.prepare("SELECT COUNT(*) AS n FROM trips WHERE chat_id = ?1").bind(chatId).first();
    if (n.n >= PLUS_LIMITS.trips) return json({ error: "too_many" }, 409);
    await db
      .prepare("INSERT INTO trips (chat_id, countries, start_day, end_day, created_at) VALUES (?1, ?2, ?3, ?4, ?5)")
      .bind(chatId, JSON.stringify(trip.countries), trip.start, trip.end, nowIso(now))
      .run();
    return ok();
  }
  if (path === "/api/trips/delete" && method === "POST") {
    await db.prepare("DELETE FROM trips WHERE chat_id = ?1 AND id = ?2").bind(chatId, Number(body.id) || 0).run();
    return ok();
  }
  if (path === "/api/places" && method === "POST") {
    if (plan !== "plus") return needPlus("place");
    const country = String(body.country || "").toUpperCase();
    const place = cleanPlace(body.place);
    if (!isCountry(country)) return json({ error: "bad_country" }, 400);
    if (!place) return json({ error: "bad_place" }, 400);
    const subs = await listSubs(db, chatId);
    // Район следит за страной из подписок: так фильтры и язык берутся из одного места
    if (!subs.some((s) => s.country === country)) return json({ error: "not_followed" }, 400);
    const n = await db.prepare("SELECT COUNT(*) AS n FROM places WHERE chat_id = ?1").bind(chatId).first();
    if (n.n >= PLUS_LIMITS.places) return json({ error: "too_many" }, 409);
    await db
      .prepare(
        "INSERT INTO places (chat_id, country, place, created_at) VALUES (?1, ?2, ?3, ?4) " +
          "ON CONFLICT (chat_id, country, place) DO NOTHING",
      )
      .bind(chatId, country, place, nowIso(now))
      .run();
    return ok();
  }
  if (path === "/api/places/delete" && method === "POST") {
    await db
      .prepare("DELETE FROM places WHERE chat_id = ?1 AND country = ?2 AND place = ?3")
      .bind(chatId, String(body.country || "").toUpperCase(), String(body.place || ""))
      .run();
    return ok();
  }
  if (path === "/api/groups/code" && method === "POST") {
    if (plan !== "plus") return needPlus("group");
    const n = await db.prepare("SELECT COUNT(*) AS n FROM chat_groups WHERE chat_id = ?1").bind(chatId).first();
    if (n.n >= PLUS_LIMITS.groups) return json({ error: "too_many" }, 409);
    const code = randomCode();
    const expires = nowIso(now + CODE_TTL_MS);
    await db.batch([
      // Старые коды этого человека больше не нужны; заодно чистим просроченные чужие
      db.prepare("DELETE FROM link_codes WHERE chat_id = ?1 OR expires_at < ?2").bind(chatId, nowIso(now)),
      db.prepare("INSERT INTO link_codes (code, chat_id, expires_at) VALUES (?1, ?2, ?3)").bind(code, chatId, expires),
    ]);
    return json({ code, expires_at: expires });
  }
  if (path === "/api/groups/delete" && method === "POST") {
    await db.prepare("DELETE FROM chat_groups WHERE chat_id = ?1 AND group_id = ?2").bind(chatId, Number(body.group_id) || 0).run();
    return ok();
  }
  if (path === "/api/invoice" && method === "POST") {
    if (!paymentsEnabled(env)) return json({ error: "disabled" }, 404);
    const link = await createInvoice(env, chatId, user.lang);
    return link ? json({ link }) : json({ error: "telegram" }, 502);
  }
  return json({ error: "not_found" }, 404);
}

// ---------- для GitHub Actions ----------

async function groupsOf(db, chatIds) {
  const out = new Map();
  const ids = [...new Set(chatIds)];
  for (let i = 0; i < ids.length; i += IN_CHUNK) {
    const part = ids.slice(i, i + IN_CHUNK);
    const marks = part.map((_, j) => "?" + (j + 1)).join(", ");
    const { results } = await db
      .prepare("SELECT chat_id, group_id FROM chat_groups WHERE chat_id IN (" + marks + ")")
      .bind(...part)
      .all();
    for (const r of results || []) {
      if (!out.has(r.chat_id)) out.set(r.chat_id, []);
      out.get(r.chat_id).push(r.group_id);
    }
  }
  return out;
}

function userItem(r, env, now) {
  const plan = effectivePlan(r, env, now);
  return { chat_id: r.chat_id, lang: r.lang, plan, settings: parseStoredSettings(r.settings), countries: {}, trip_countries: [], groups: [] };
}

/** Подписчики изменившихся стран + те, у кого идёт поездка в эти страны (Plus). */
export async function recipients(db, countries, env, now) {
  const wanted = [...new Set(countries.filter(isCountry))];
  const byChat = new Map();
  const day = today(now);
  for (let i = 0; i < wanted.length; i += IN_CHUNK) {
    const part = wanted.slice(i, i + IN_CHUNK);
    const marks = part.map((_, j) => "?" + (j + 1)).join(", ");
    const { results } = await db
      .prepare(
        "SELECT s.chat_id, s.country, s.name, u.lang, u.plan, u.plus_until, u.settings FROM subs s " +
          "JOIN users u ON u.chat_id = s.chat_id WHERE u.blocked = 0 AND s.country IN (" + marks + ")",
      )
      .bind(...part)
      .all();
    for (const r of results || []) {
      if (!byChat.has(r.chat_id)) byChat.set(r.chat_id, userItem(r, env, now));
      byChat.get(r.chat_id).countries[r.country] = r.name || r.country;
    }
  }
  if (wanted.length) {
    const set = new Set(wanted);
    const { results } = await db
      .prepare(
        "SELECT t.chat_id, t.countries, u.lang, u.plan, u.plus_until, u.settings FROM trips t " +
          "JOIN users u ON u.chat_id = t.chat_id WHERE u.blocked = 0 AND t.start_day <= ?1 AND t.end_day >= ?1",
      )
      .bind(day)
      .all();
    for (const r of results || []) {
      if (effectivePlan(r, env, now) !== "plus") continue;
      for (const [code, name] of Object.entries(parseObj(r.countries))) {
        if (!set.has(code)) continue;
        if (!byChat.has(r.chat_id)) byChat.set(r.chat_id, userItem(r, env, now));
        const item = byChat.get(r.chat_id);
        if (!item.countries[code]) item.countries[code] = name;
        if (!item.trip_countries.includes(code)) item.trip_countries.push(code);
      }
    }
  }
  const plus = [...byChat.values()].filter((x) => x.plan === "plus").map((x) => x.chat_id);
  const groups = await groupsOf(db, plus);
  for (const id of plus) byChat.get(id).groups = groups.get(id) || [];
  return [...byChat.values()];
}

async function plusUsers(db, sql, params, env, now) {
  const { results } = await db.prepare(sql).bind(...params).all();
  return (results || []).filter((r) => effectivePlan(r, env, now) === "plus");
}

async function places(db, env, now) {
  const rows = await plusUsers(
    db,
    "SELECT p.chat_id, p.country, p.place, p.last_level, u.lang, u.plan, u.plus_until, s.name FROM places p " +
      "JOIN users u ON u.chat_id = p.chat_id LEFT JOIN subs s ON s.chat_id = p.chat_id AND s.country = p.country " +
      "WHERE u.blocked = 0",
    [],
    env,
    now,
  );
  const byChat = new Map();
  for (const r of rows) {
    if (!byChat.has(r.chat_id)) byChat.set(r.chat_id, { chat_id: r.chat_id, lang: r.lang, groups: [], places: [] });
    byChat.get(r.chat_id).places.push({ country: r.country, name: r.name || r.country, place: r.place, last_level: r.last_level });
  }
  const groups = await groupsOf(db, [...byChat.keys()]);
  for (const [id, item] of byChat) item.groups = groups.get(id) || [];
  return [...byChat.values()];
}

async function tripsDue(db, env, now) {
  const day = today(now);
  // Автоотключение: закончившиеся поездки удаляем
  await db.prepare("DELETE FROM trips WHERE end_day < ?1").bind(day).run();
  const rows = await plusUsers(
    db,
    "SELECT t.id, t.chat_id, t.countries, t.start_day, t.end_day, u.lang, u.plan, u.plus_until FROM trips t " +
      "JOIN users u ON u.chat_id = t.chat_id WHERE u.blocked = 0 AND t.summary_sent = 0 AND t.start_day <= ?1",
    [addDays(day, 3)],
    env,
    now,
  );
  const groups = await groupsOf(db, rows.map((r) => r.chat_id));
  return rows.map((r) => ({
    id: r.id,
    chat_id: r.chat_id,
    lang: r.lang,
    countries: parseObj(r.countries),
    start: r.start_day,
    end: r.end_day,
    groups: groups.get(r.chat_id) || [],
  }));
}

async function weeklyDue(db, env, now) {
  // 6,5 дня, а не 7: запуски по расписанию плавают, и сводка не должна съезжать на день
  const border = nowIso(now - 6.5 * DAY_MS);
  const users = (
    await plusUsers(
      db,
      "SELECT chat_id, lang, plan, plus_until, settings FROM users WHERE blocked = 0 AND (last_weekly IS NULL OR last_weekly < ?1)",
      [border],
      env,
      now,
    )
  ).filter((u) => parseStoredSettings(u.settings).weekly);
  const out = [];
  for (let i = 0; i < users.length; i += IN_CHUNK) {
    const part = users.slice(i, i + IN_CHUNK);
    const marks = part.map((_, j) => "?" + (j + 1)).join(", ");
    const { results } = await db
      .prepare("SELECT chat_id, country, name FROM subs WHERE chat_id IN (" + marks + ")")
      .bind(...part.map((u) => u.chat_id))
      .all();
    const subs = new Map();
    for (const r of results || []) {
      if (!subs.has(r.chat_id)) subs.set(r.chat_id, {});
      subs.get(r.chat_id)[r.country] = r.name || r.country;
    }
    for (const u of part) if (subs.has(u.chat_id)) out.push({ chat_id: u.chat_id, lang: u.lang, countries: subs.get(u.chat_id), groups: [] });
  }
  const groups = await groupsOf(db, out.map((x) => x.chat_id));
  for (const x of out) x.groups = groups.get(x.chat_id) || [];
  return out;
}

async function stats(db, now) {
  const [users, subs, counters, uniques, notifyMe, plus, paid, extras, usersRef, subsRef] = await db.batch([
    db.prepare("SELECT COUNT(*) AS n, SUM(blocked) AS blocked FROM users"),
    db.prepare("SELECT COUNT(*) AS n, COUNT(DISTINCT chat_id) AS users FROM subs"),
    db.prepare("SELECT name, day, n FROM counters ORDER BY day DESC LIMIT 200"),
    db.prepare("SELECT name, COUNT(*) AS users, SUM(n) AS clicks FROM clicks GROUP BY name"),
    db.prepare("SELECT COUNT(*) AS n FROM users WHERE notify_me_at IS NOT NULL"),
    db.prepare("SELECT COUNT(*) AS n FROM users WHERE plan = 'plus' OR plus_until > ?1").bind(nowIso(now)),
    db.prepare("SELECT COUNT(*) AS n, COALESCE(SUM(stars), 0) AS stars FROM payments"),
    db.prepare(
      "SELECT (SELECT COUNT(*) FROM trips) AS trips, (SELECT COUNT(*) FROM places) AS places, (SELECT COUNT(*) FROM chat_groups) AS groups_n",
    ),
    db.prepare("SELECT ref, COUNT(*) AS users FROM users WHERE ref IS NOT NULL GROUP BY ref"),
    db.prepare("SELECT ref, COUNT(*) AS n, COUNT(DISTINCT chat_id) AS users FROM subs WHERE ref IS NOT NULL GROUP BY ref"),
  ]);
  return {
    users: users.results[0],
    subs: subs.results[0],
    clicks: uniques.results,
    notify_me: notifyMe.results[0].n,
    plus_users: plus.results[0].n,
    payments: paid.results[0],
    plus_usage: extras.results[0],
    by_day: counters.results,
    // Источники по меткам start_param: новые пользователи и оформленные подписки
    refs: { users: usersRef.results, subs: subsRef.results },
  };
}

function idList(body, key) {
  return (Array.isArray(body[key]) ? body[key] : []).filter(Number.isSafeInteger).slice(0, MAX_BATCH);
}

async function handleInternal(request, env, path, now) {
  const auth = request.headers.get("authorization") || "";
  if (!env.NOTIFY_TOKEN || !safeEqual(auth, "Bearer " + env.NOTIFY_TOKEN)) return json({ error: "unauthorized" }, 401);
  const db = env.DB;
  const body = request.method === "POST" ? (await readJson(request)) || {} : {};
  if (path === "/internal/recipients" && request.method === "POST") {
    const countries = Array.isArray(body.countries) ? body.countries : [];
    return json({ recipients: await recipients(db, countries, env, now) });
  }
  if (path === "/internal/blocked" && request.method === "POST") {
    const ids = idList(body, "chat_ids");
    if (ids.length) await db.batch(ids.map((id) => db.prepare("UPDATE users SET blocked = 1 WHERE chat_id = ?1").bind(id)));
    return json({ ok: true, updated: ids.length });
  }
  if (path === "/internal/groups_gone" && request.method === "POST") {
    const ids = idList(body, "group_ids");
    if (ids.length) await db.batch(ids.map((id) => db.prepare("DELETE FROM chat_groups WHERE group_id = ?1").bind(id)));
    return json({ ok: true, updated: ids.length });
  }
  if (path === "/internal/places" && request.method === "GET") return json({ users: await places(db, env, now) });
  if (path === "/internal/places_update" && request.method === "POST") {
    const items = (Array.isArray(body.items) ? body.items : [])
      .filter((x) => x && Number.isSafeInteger(x.chat_id) && isCountry(x.country) && typeof x.place === "string")
      .slice(0, MAX_BATCH);
    if (items.length) {
      await db.batch(
        items.map((x) =>
          db
            .prepare("UPDATE places SET last_level = ?1 WHERE chat_id = ?2 AND country = ?3 AND place = ?4")
            .bind(Number.isInteger(x.level) ? x.level : null, x.chat_id, x.country, x.place),
        ),
      );
    }
    return json({ ok: true, updated: items.length });
  }
  if (path === "/internal/trips_due" && request.method === "POST") return json({ trips: await tripsDue(db, env, now) });
  if (path === "/internal/trips_sent" && request.method === "POST") {
    const ids = idList(body, "ids");
    if (ids.length) await db.batch(ids.map((id) => db.prepare("UPDATE trips SET summary_sent = 1 WHERE id = ?1").bind(id)));
    return json({ ok: true, updated: ids.length });
  }
  if (path === "/internal/weekly_due" && request.method === "POST") return json({ users: await weeklyDue(db, env, now) });
  if (path === "/internal/weekly_sent" && request.method === "POST") {
    const ids = idList(body, "chat_ids");
    if (ids.length) {
      await db.batch(ids.map((id) => db.prepare("UPDATE users SET last_weekly = ?1 WHERE chat_id = ?2").bind(nowIso(now), id)));
    }
    return json({ ok: true, updated: ids.length });
  }
  if (path === "/internal/stats" && request.method === "GET") return json(await stats(db, now));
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
  if (path.startsWith("/internal/")) return handleInternal(request, env, path, now);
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
