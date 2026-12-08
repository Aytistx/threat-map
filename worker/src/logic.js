// Чистая логика воркера: лимиты, настройки, тексты бота. Без D1 и сети — тестируется в node.

export const LANGS = ["en", "es", "ru", "uk"];
export const SOURCES = ["us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp"];
export const FREE_COUNTRY_LIMIT = 3;
// Plus пока без оплаты: лимит нужен только чтобы один аккаунт не раздул базу
export const PLUS_COUNTRY_LIMIT = 100;
// Категории Plus. Тот же список — PAID_CATS в threatmap/core/notify.py
// (рассылка фильтрует по нему); совпадение проверяет tests/test_notify.py
export const PAID_CATS = ["level_up", "level_down", "wording", "airspace", "disaster"];
export const CATS = ["urgent", ...PAID_CATS];
// subscribe / notify_me — витрина Plus; gate_* — человек нажал на платную функцию
// (по ним видно, какая функция Plus нужна больше всего)
export const CLICK_NAMES = [
  "subscribe",
  "notify_me",
  "gate_limit",
  "gate_cat",
  "gate_trip",
  "gate_place",
  "gate_group",
  "gate_weekly",
];
// Метки источника в start_param: TR_seo — кнопка «Уведомления в Telegram» на странице страны.
// Только из списка: start_param может прислать кто угодно, база не должна копить мусор
export const REFS = ["seo"];

/** start_param → метка источника или null: "TR_seo" → "seo", "TR" → null. */
export function refFromStart(startParam) {
  const m = /^(?:[A-Za-z]{2}_)?([a-z]{2,16})$/.exec(String(startParam || ""));
  return m && REFS.includes(m[1]) ? m[1] : null;
}

export const PLUS_LIMITS = { trips: 10, places: 20, groups: 3, tripCountries: 10, tripDays: 120 };
export const PLUS_DAYS = 30; // одна оплата Stars — месяц

export function defaultSettings() {
  return {
    cats: { urgent: true, level_up: true, level_down: false, wording: false, airspace: false, disaster: false },
    weekly: false, // личная недельная сводка (Plus)
    sources: [], // пусто — все МИДы
    quiet: { on: false, from: 23, to: 8, urgent: true },
    tz: 0, // смещение от UTC в минутах (восток — плюс)
  };
}

function hour(v, fallback) {
  return Number.isInteger(v) && v >= 0 && v <= 23 ? v : fallback;
}

/** Настройки из запроса → только известные поля в допустимых границах. */
export function normalizeSettings(raw) {
  const d = defaultSettings();
  if (!raw || typeof raw !== "object") return d;
  const cats = raw.cats && typeof raw.cats === "object" ? raw.cats : {};
  for (const c of CATS) if (typeof cats[c] === "boolean") d.cats[c] = cats[c];
  if (Array.isArray(raw.sources)) {
    d.sources = SOURCES.filter((s) => raw.sources.includes(s));
  }
  const q = raw.quiet && typeof raw.quiet === "object" ? raw.quiet : {};
  if (typeof raw.weekly === "boolean") d.weekly = raw.weekly;
  if (typeof q.on === "boolean") d.quiet.on = q.on;
  if (typeof q.urgent === "boolean") d.quiet.urgent = q.urgent;
  d.quiet.from = hour(q.from, d.quiet.from);
  d.quiet.to = hour(q.to, d.quiet.to);
  // Реальные пояса — от −12:00 до +14:00
  if (Number.isInteger(raw.tz) && raw.tz >= -720 && raw.tz <= 840) d.tz = raw.tz;
  return d;
}

export function parseStoredSettings(text) {
  try {
    return normalizeSettings(JSON.parse(text || "{}"));
  } catch {
    return defaultSettings();
  }
}

/**
 * Действующий план: plan='plus' (выдан вручную), оплаченный plus_until в будущем
 * или chat_id в переменной PLUS_CHAT_IDS (Vadym — чтобы самому проверить Plus без оплаты).
 */
export function effectivePlan(user, env, nowMs) {
  if (!user) return "free";
  if (user.plan === "plus") return "plus";
  if (user.plus_until && Date.parse(user.plus_until) > nowMs) return "plus";
  const ids = String((env && env.PLUS_CHAT_IDS) || "")
    .split(/[\s,]+/)
    .filter(Boolean);
  return ids.includes(String(user.chat_id)) ? "plus" : "free";
}

export function addDays(day, n) {
  const d = new Date(day + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export function isDay(s) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const d = new Date(s + "T00:00:00Z");
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s;
}

/** Поездка из запроса → {countries, start, end} или код ошибки. */
export function validateTrip(body, today) {
  const raw = body && typeof body.countries === "object" && body.countries ? body.countries : {};
  const countries = {};
  for (const [code, name] of Object.entries(raw)) {
    if (isCountry(code)) countries[code] = cleanName(name, code);
  }
  const n = Object.keys(countries).length;
  if (n === 0 || n > PLUS_LIMITS.tripCountries) return { error: "bad_countries" };
  const start = body.start;
  const end = body.end;
  if (!isDay(start) || !isDay(end) || end < start) return { error: "bad_dates" };
  if (end < today) return { error: "past" };
  if (addDays(start, PLUS_LIMITS.tripDays) < end) return { error: "too_long" };
  return { countries, start, end };
}

/** Район или город: буквы любого алфавита, пробел, дефис, апостроф, точка; 2–40 символов. */
export function cleanPlace(s) {
  if (typeof s !== "string") return "";
  const t = s.normalize("NFC").replace(/\s+/g, " ").trim();
  return /^[\p{L}][\p{L}\p{M} .'’-]{1,39}$/u.test(t) ? t : "";
}

export function countryLimit(plan) {
  return plan === "plus" ? PLUS_COUNTRY_LIMIT : FREE_COUNTRY_LIMIT;
}

export function pickLang(code) {
  const base = String(code || "").toLowerCase().split("-")[0];
  return LANGS.includes(base) ? base : "en";
}

export function isCountry(code) {
  return typeof code === "string" && /^[A-Z]{2}$/.test(code);
}

// Название с клиента — только для текста уведомления; режем, чтобы не хранить мусор
export function cleanName(name, code) {
  const s = typeof name === "string" ? name.replace(/[\u0000-\u001f<>]/g, "").trim() : "";
  return s.slice(0, 60) || code;
}

const TEXTS = {
  en: {
    welcome: "Trip or Skip — official travel advisories from 10 foreign ministries on one map.\n\nOpen the map, pick a country and tap 🔔 Follow — I'll message you when ministries warn about it.",
    open: "Open the map",
    list_empty: "You don't follow any countries yet. Open the map and tap 🔔 Follow on a country.",
    list: "You follow:",
    stopped: "Done — all subscriptions removed. You can follow countries again any time on the map.",
    help: "Commands: /list — your countries, /stop — unsubscribe from everything.",
    group_connected: "Done — this group will now receive Trip or Skip alerts.",
    group_bad_code: "This code is invalid or expired. Get a new one in the map: My countries → Groups.",
    group_help: "To get alerts here, open the map → My countries → Groups, get a code and send /connect CODE in this group.",
    group_private_only: "Groups are connected from the group itself: add me there and send /connect CODE.",
    paid_thanks: "Thank you! Plus is active until {date}.",
  },
  es: {
    welcome: "Trip or Skip: alertas de viaje oficiales de 10 ministerios de exteriores en un solo mapa.\n\nAbre el mapa, elige un país y toca 🔔 Seguir: te escribiré cuando los ministerios emitan alertas sobre él.",
    open: "Abrir el mapa",
    list_empty: "Todavía no sigues ningún país. Abre el mapa y toca 🔔 Seguir en un país.",
    list: "Sigues:",
    stopped: "Listo: se eliminaron todas las suscripciones. Puedes volver a seguir países en el mapa cuando quieras.",
    help: "Comandos: /list — tus países, /stop — cancelar todas las suscripciones.",
    group_connected: "Listo: este grupo recibirá las alertas de Trip or Skip.",
    group_bad_code: "El código no es válido o caducó. Obtén uno nuevo en el mapa: Mis países → Grupos.",
    group_help: "Para recibir alertas aquí, abre el mapa → Mis países → Grupos, obtén un código y envía /connect CÓDIGO en este grupo.",
    group_private_only: "Los grupos se conectan desde el propio grupo: añádeme allí y envía /connect CÓDIGO.",
    paid_thanks: "¡Gracias! Plus está activo hasta el {date}.",
  },
  ru: {
    welcome: "Trip or Skip — официальные предупреждения для путешественников от 10 МИДов на одной карте.\n\nОткройте карту, выберите страну и нажмите 🔔 Следить — я напишу, когда МИДы предупредят о ней.",
    open: "Открыть карту",
    list_empty: "Вы пока не следите ни за одной страной. Откройте карту и нажмите 🔔 Следить в карточке страны.",
    list: "Вы следите:",
    stopped: "Готово — все подписки удалены. Снова подписаться можно на карте в любой момент.",
    help: "Команды: /list — ваши страны, /stop — отписаться от всего.",
    group_connected: "Готово — в эту группу будут приходить уведомления Trip or Skip.",
    group_bad_code: "Код неверный или устарел. Получите новый на карте: Мои страны → Группы.",
    group_help: "Чтобы уведомления приходили сюда, откройте карту → Мои страны → Группы, получите код и отправьте в этой группе /connect КОД.",
    group_private_only: "Группа подключается из самой группы: добавьте меня туда и отправьте /connect КОД.",
    paid_thanks: "Спасибо! Plus действует до {date}.",
  },
  uk: {
    welcome: "Trip or Skip — офіційні попередження для мандрівників від 10 МЗС на одній карті.\n\nВідкрийте карту, оберіть країну й натисніть 🔔 Стежити — я напишу, коли МЗС попередять про неї.",
    open: "Відкрити карту",
    list_empty: "Ви поки не стежите за жодною країною. Відкрийте карту й натисніть 🔔 Стежити в картці країни.",
    list: "Ви стежите:",
    stopped: "Готово — усі підписки видалено. Знову підписатися можна на карті будь-коли.",
    help: "Команди: /list — ваші країни, /stop — відписатися від усього.",
    group_connected: "Готово — у цю групу надходитимуть сповіщення Trip or Skip.",
    group_bad_code: "Код неправильний або застарів. Отримайте новий на карті: Мої країни → Групи.",
    group_help: "Щоб сповіщення надходили сюди, відкрийте карту → Мої країни → Групи, отримайте код і надішліть у цій групі /connect КОД.",
    group_private_only: "Група підключається з самої групи: додайте мене туди й надішліть /connect КОД.",
    paid_thanks: "Дякуємо! Plus діє до {date}.",
  },
};

export function botText(lang, key, vars) {
  let text = (TEXTS[lang] || TEXTS.en)[key] || TEXTS.en[key];
  for (const [k, v] of Object.entries(vars || {})) text = text.replace("{" + k + "}", String(v));
  return text;
}

/** Команда из текста сообщения: "/start TR" → {cmd: "start", arg: "TR"}; "/list@bot" → list. */
export function parseCommand(text) {
  const m = /^\/([a-z_]+)(?:@\w+)?(?:\s+(\S+))?/i.exec(String(text || "").trim());
  return m ? { cmd: m[1].toLowerCase(), arg: m[2] || "" } : null;
}

export function mapUrl(siteUrl, country) {
  return isCountry(country) ? siteUrl + "#country=" + country : siteUrl;
}
