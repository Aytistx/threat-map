// Проверка initData Telegram Mini App (core.telegram.org/bots/webapps, «Validating data»).
// Без неё любой мог бы подписать на страны чужой chat_id и слать ему уведомления.

const enc = new TextEncoder();

async function hmac(keyBytes, data) {
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(data)));
}

function toHex(bytes) {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

// Сравнение без раннего выхода: по времени ответа нельзя подбирать подпись
export function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/**
 * @param {string} initData строка Telegram.WebApp.initData
 * @param {string} botToken
 * @param {number} nowSec текущее время в секундах (аргументом — ради тестов)
 * @param {number} maxAgeSec Mini App может долго висеть открытой — сутки
 * @returns {Promise<{user: {id: number, language_code?: string}, startParam: string} | null>}
 */
export async function verifyInitData(initData, botToken, nowSec, maxAgeSec = 86400) {
  if (!initData || !botToken) return null;
  const params = new URLSearchParams(initData);
  const hash = params.get("hash");
  if (!hash) return null;
  const pairs = [];
  for (const [k, v] of params) if (k !== "hash") pairs.push([k, v]);
  pairs.sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : 0));
  const checkString = pairs.map(([k, v]) => k + "=" + v).join("\n");
  const secret = await hmac(enc.encode("WebAppData"), botToken);
  if (!safeEqual(toHex(await hmac(secret, checkString)), hash)) return null;
  const authDate = Number(params.get("auth_date"));
  if (!Number.isFinite(authDate) || nowSec - authDate > maxAgeSec) return null;
  let user;
  try {
    user = JSON.parse(params.get("user") || "null");
  } catch {
    return null;
  }
  if (!user || !Number.isSafeInteger(user.id) || user.id <= 0) return null;
  return { user, startParam: params.get("start_param") || "" };
}
