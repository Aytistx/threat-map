// Чистая логика воркера: лимиты, настройки, тексты бота. Без D1 и сети — тестируется в node.

export const LANGS = ["en", "es", "ru", "uk"];
export const SOURCES = ["us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp"];
export const FREE_COUNTRY_LIMIT = 3;
// Plus пока без оплаты: лимит нужен только чтобы один аккаунт не раздул базу
export const PLUS_COUNTRY_LIMIT = 100;
// Категории Plus. Тот же список — PAID_CATS в threatmap/core/notify.py
// (рассылка фильтрует по нему); совпадение проверяет tests/test_notify.py
export const PAID_CATS = ["level_up", "level_down", "wording", "airspace"];
export const CATS = ["urgent", ...PAID_CATS];
export const CLICK_NAMES = ["subscribe", "notify_me"];

export function defaultSettings() {
  return {
    cats: { urgent: true, level_up: true, level_down: false, wording: false, airspace: false },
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
  },
  es: {
    welcome: "Trip or Skip: alertas de viaje oficiales de 10 ministerios de exteriores en un solo mapa.\n\nAbre el mapa, elige un país y toca 🔔 Seguir: te escribiré cuando los ministerios emitan alertas sobre él.",
    open: "Abrir el mapa",
    list_empty: "Todavía no sigues ningún país. Abre el mapa y toca 🔔 Seguir en un país.",
    list: "Sigues:",
    stopped: "Listo: se eliminaron todas las suscripciones. Puedes volver a seguir países en el mapa cuando quieras.",
    help: "Comandos: /list — tus países, /stop — cancelar todas las suscripciones.",
  },
  ru: {
    welcome: "Trip or Skip — официальные предупреждения для путешественников от 10 МИДов на одной карте.\n\nОткройте карту, выберите страну и нажмите 🔔 Следить — я напишу, когда МИДы предупредят о ней.",
    open: "Открыть карту",
    list_empty: "Вы пока не следите ни за одной страной. Откройте карту и нажмите 🔔 Следить в карточке страны.",
    list: "Вы следите:",
    stopped: "Готово — все подписки удалены. Снова подписаться можно на карте в любой момент.",
    help: "Команды: /list — ваши страны, /stop — отписаться от всего.",
  },
  uk: {
    welcome: "Trip or Skip — офіційні попередження для мандрівників від 10 МЗС на одній карті.\n\nВідкрийте карту, оберіть країну й натисніть 🔔 Стежити — я напишу, коли МЗС попередять про неї.",
    open: "Відкрити карту",
    list_empty: "Ви поки не стежите за жодною країною. Відкрийте карту й натисніть 🔔 Стежити в картці країни.",
    list: "Ви стежите:",
    stopped: "Готово — усі підписки видалено. Знову підписатися можна на карті будь-коли.",
    help: "Команди: /list — ваші країни, /stop — відписатися від усього.",
  },
};

export function botText(lang, key) {
  return (TEXTS[lang] || TEXTS.en)[key] || TEXTS.en[key];
}

/** Команда из текста сообщения: "/start TR" → {cmd: "start", arg: "TR"}; "/list@bot" → list. */
export function parseCommand(text) {
  const m = /^\/([a-z_]+)(?:@\w+)?(?:\s+(\S+))?/i.exec(String(text || "").trim());
  return m ? { cmd: m[1].toLowerCase(), arg: m[2] || "" } : null;
}

export function mapUrl(siteUrl, country) {
  return isCountry(country) ? siteUrl + "#country=" + country : siteUrl;
}
