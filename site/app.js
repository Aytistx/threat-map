// Карта: статичные JSON из data/, без сборщика и без тайлов.
(function () {
  "use strict";

  var LANGS = ["en", "es", "ru", "uk"];
  var COLORS = { 0: "#6e9f7b", 1: "#d4a73c", 2: "#d7713a", 3: "#b23a3a", none: "#a0a8b2" };
  var SOURCE_ORDER = ["us", "uk", "de", "ca", "nl", "nz", "fi", "tw", "at", "jp"];
  // Язык оригинала выдержки — для атрибута lang (озвучка, переносы)
  var SOURCE_LANG = { de: "de", nl: "nl", fi: "fi", tw: "zh-Hant", at: "de", jp: "ja" };
  function srcLang(src) { return SOURCE_LANG[src] || "en"; }
  var tg = window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData !== undefined
    ? window.Telegram.WebApp : null;

  // INFORM: 5 классов риска, отдельная сине-фиолетовая шкала — чтобы не путать с уровнями МИДов
  var INFORM_CLASSES = ["Very Low", "Low", "Medium", "High", "Very High"];
  var INFORM_COLORS = ["#d4e1ee", "#a7c1de", "#7b9ccc", "#5a6db3", "#46348a"];
  // Разброс оценок МИДов (0 — согласны, 3 — «обычные меры» против «не ехать»)
  var SPREAD_COLORS = ["#d3e6d7", "#e9c8df", "#c77dba", "#8e3a85"];
  // GDACS: уровни оповещения о бедствиях — свои цвета, это не шкала МИДов
  var GDACS_COLORS = { Green: "#3f9a5c", Orange: "#e3892b", Red: "#c4352b" };
  var GDACS_RADIUS = { Green: 4, Orange: 7, Red: 9 };
  var state = { lang: "en", view: "consensus", details: {}, detailErrors: {}, inform: null, gdacs: null, gdacsLayer: null, countries: {}, meta: null, layer: null, selected: null,
    map: null, layersByIso: {}, changes: null, panel: null, query: "", listSort: "risk",
    admin1: {}, districtLayer: null };

  // ---- язык ----
  function storageGet(key) { try { return window.localStorage.getItem(key); } catch (e) { return null; } }
  function storageSet(key, value) { try { window.localStorage.setItem(key, value); } catch (e) { /* нет storage */ } }

  function detectLang() {
    var fromUrl = new URLSearchParams(location.search).get("lang");
    if (LANGS.indexOf(fromUrl) >= 0) return fromUrl;
    var saved = storageGet("tm_lang");
    if (LANGS.indexOf(saved) >= 0) return saved;
    var code = (tg && tg.initDataUnsafe && tg.initDataUnsafe.user && tg.initDataUnsafe.user.language_code)
      || navigator.language || "en";
    code = String(code).slice(0, 2).toLowerCase();
    if (code === "ua") code = "uk";
    return LANGS.indexOf(code) >= 0 ? code : "en";
  }

  function t(key, vars) {
    var dict = window.I18N[state.lang] || window.I18N.en;
    var s = dict[key] !== undefined ? dict[key] : (window.I18N.en[key] || key);
    if (vars) Object.keys(vars).forEach(function (k) { s = s.split("{" + k + "}").join(vars[k]); });
    return s;
  }

  var regionNames = {};
  function countryName(iso) {
    try {
      if (!regionNames[state.lang]) regionNames[state.lang] = new Intl.DisplayNames([state.lang], { type: "region" });
      return regionNames[state.lang].of(iso) || iso;
    } catch (e) { return iso; }
  }

  function formatDate(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d)) return "—";
    return d.toLocaleDateString(state.lang, { year: "numeric", month: "short", day: "numeric" });
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  // ---- штриховка: узор на каждый уровень, цвет фона = цвет уровня ----
  function buildHatches() {
    var defs = document.getElementById("hatch-defs");
    var html = "";
    Object.keys(COLORS).forEach(function (k) {
      html += '<pattern id="hatch-' + k + '" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
        + '<rect width="6" height="6" fill="' + COLORS[k] + '"/>'
        + '<rect width="2" height="6" fill="rgba(255,255,255,0.55)"/></pattern>';
    });
    defs.innerHTML = html;
  }

  function levelFor(c) {
    if (!c) return null;
    return state.view === "max" ? c.max : c.consensus;
  }

  function informFill(iso) {
    var s = state.inform && state.inform.countries[iso];
    var i = s ? INFORM_CLASSES.indexOf(s.risk_class) : -1;
    return i >= 0 ? INFORM_COLORS[i] : COLORS.none;
  }

  function styleFor(feature) {
    var c = state.countries[feature.properties.iso];
    var level = levelFor(c);
    var key = level === null || level === undefined ? "none" : String(level);
    var fill = state.view === "gdacs" ? (document.documentElement.dataset.theme === "dark" ? "#3a4552" : "#c9d1d9")
      : state.view === "inform" ? informFill(feature.properties.iso)
      : state.view === "spread" ? (c && c.spread !== null && c.spread !== undefined ? SPREAD_COLORS[c.spread] : COLORS.none)
      : c && c.partial ? "url(#hatch-" + key + ")" : COLORS[key];
    var selected = state.selected === feature.properties.iso;
    var dimmed = state.selected && !selected;
    var edge = getComputedStyle(document.documentElement).getPropertyValue("--land-edge").trim() || "#fff";
    return {
      fillColor: fill, fillOpacity: dimmed ? 0.45 : (c ? 0.95 : 0.5),
      color: selected ? (document.documentElement.dataset.theme === "dark" ? "#ffffff" : "#17222d") : edge,
      weight: selected ? 2.2 : 0.7, opacity: 1
    };
  }

  // ---- изменения ----
  function levelName(l) { return l === null || l === undefined ? "?" : t("level_" + l); }

  function describeChange(c) {
    return t("chg_" + c.kind, {
      src: c.src ? t("src_" + c.src) : "", before: levelName(c.before), after: levelName(c.after)
    });
  }

  function changeItem(c, withCountry) {
    var html = '<div class="chg" data-strength="' + esc(c.strength) + '"><span class="chg-dot"></span><div>';
    if (withCountry) html += '<button type="button" class="chg-country" data-iso="' + esc(c.country) + '">' + esc(countryName(c.country)) + "</button>";
    html += '<div class="chg-text">' + esc(describeChange(c)) + "</div>";
    if (c.evidence && c.kind !== "level_up" && c.kind !== "level_down") {
      var tr = c.evidence_tr && c.evidence_tr[state.lang];
      var origLang = srcLang(c.src);
      // Как в карточке: перевод по умолчанию, оригинал по кнопке, перевод подписан как машинный
      html += tr
        ? '<div class="chg-ev"><div class="chg-evidence" lang="' + state.lang + '">«' + esc(tr) + "»</div>"
          + '<div class="chg-evidence" lang="' + origLang + '" hidden>«' + esc(c.evidence) + "»</div>"
          + '<div class="excerpt-note"><span>' + esc(t("machine_translation")) + "</span>"
          + '<button type="button" class="link-btn" data-ev-toggle>' + esc(t("show_original")) + "</button></div></div>"
        : '<div class="chg-evidence" lang="' + origLang + '">«' + esc(c.evidence) + "»</div>";
    }
    if (c.kind === "wording_changed" && c.previous) {
      html += '<div class="diff-box"><button type="button" class="link-btn" data-diff-toggle>' + esc(t("compare_prev")) + "</button>"
        + '<div class="diff" hidden>' + diffHtml(c.previous, c.evidence, srcLang(c.src))
        + '<p class="note">' + esc(t("diff_note")) + "</p></div></div>";
    }
    html += '<div class="chg-meta"><span>' + esc(formatDate(c.at)) + "</span>";
    if (c.url) html += '<button type="button" class="link-btn" data-open="' + esc(c.url) + '">' + esc(t("open_source")) + " ↗</button>";
    // Архив страницы — чтобы проверить формулировку, даже если МИД её уже поменял снова
    if (c.url && c.kind === "wording_changed") {
      html += '<button type="button" class="link-btn" data-open="https://web.archive.org/web/*/' + esc(c.url) + '">' + esc(t("archive_link")) + " ↗</button>";
    }
    html += "</div></div></div>";
    return html;
  }

  // ---- «было / стало»: пословное сравнение двух выдержек ----
  // Выдержки короткие (до ~300 символов), поэтому хватает простой таблицы LCS
  function wordDiff(a, b) {
    var x = a.split(/\s+/).filter(Boolean), y = b.split(/\s+/).filter(Boolean);
    var n = x.length, m = y.length, i, j;
    var dp = [];
    for (i = 0; i <= n; i++) { dp.push(new Array(m + 1).fill(0)); }
    for (i = n - 1; i >= 0; i--) {
      for (j = m - 1; j >= 0; j--) {
        dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
    var out = [];
    i = 0; j = 0;
    while (i < n && j < m) {
      if (x[i] === y[j]) { out.push(["=", x[i]]); i++; j++; }
      else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push(["-", x[i]]); i++; }
      else { out.push(["+", y[j]]); j++; }
    }
    for (; i < n; i++) out.push(["-", x[i]]);
    for (; j < m; j++) out.push(["+", y[j]]);
    return out;
  }

  function diffHtml(before, after, lang) {
    var ops = wordDiff(before, after);
    var was = ops.filter(function (o) { return o[0] !== "+"; }).map(function (o) {
      return o[0] === "-" ? "<del>" + esc(o[1]) + "</del>" : esc(o[1]);
    }).join(" ");
    var now = ops.filter(function (o) { return o[0] !== "-"; }).map(function (o) {
      return o[0] === "+" ? "<ins>" + esc(o[1]) + "</ins>" : esc(o[1]);
    }).join(" ");
    return '<div class="diff-row" lang="' + lang + '"><b>' + esc(t("before_label")) + "</b>" + was + "</div>"
      + '<div class="diff-row" lang="' + lang + '"><b>' + esc(t("after_label")) + "</b>" + now + "</div>";
  }

  function bindChangeLinks(root) {
    Array.prototype.forEach.call(root.querySelectorAll("[data-open]"), function (b) {
      b.addEventListener("click", function () { openLink(b.dataset.open); });
    });
    Array.prototype.forEach.call(root.querySelectorAll(".chg-country"), function (b) {
      b.addEventListener("click", function () { openCountry(b.dataset.iso); });
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-diff-toggle]"), function (btn) {
      btn.addEventListener("click", function () {
        var box = btn.parentNode.querySelector(".diff");
        box.hidden = !box.hidden;
        btn.textContent = t(box.hidden ? "compare_prev" : "hide_compare");
      });
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-ev-toggle]"), function (btn) {
      btn.addEventListener("click", function () {
        var box = btn.closest(".chg-ev");
        var quotes = box.querySelectorAll(".chg-evidence");
        var showingOriginal = !quotes[1].hidden;
        quotes[0].hidden = !showingOriginal;
        quotes[1].hidden = showingOriginal;
        btn.textContent = t(showingOriginal ? "show_original" : "show_translation");
        box.querySelector(".excerpt-note span").textContent = t(showingOriginal ? "machine_translation" : "original_text");
      });
    });
  }

  function absUrl(path) { return new URL(path, location.href).href; }

  // Панели без страны (лента, список, «как считается») — в той же выдвижной карточке
  function showPanel(name, html) {
    state.selected = null;
    state.panel = name;
    clearDistricts();
    if (state.layer) state.layer.setStyle(styleFor);
    var body = document.getElementById("sheet-body");
    body.innerHTML = html;
    bindChangeLinks(body);
    var sheet = document.getElementById("sheet");
    sheet.classList.add("open");
    sheet.setAttribute("aria-hidden", "false");
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) { /* file:// */ }
    return body;
  }

  // Лента грузится по первому нажатию: карте changes.json (≈126 КБ) для отрисовки не нужен,
  // а число на кнопке приходит в meta.json
  var changesReq = null;
  function loadChanges() {
    if (!changesReq) {
      changesReq = loadJson("data/changes.json").then(function (d) {
        state.changes = (d && d.changes) || [];
      }, function () {
        changesReq = null; // дать повторить при следующем открытии
        state.changes = null;
        throw new Error("changes");
      });
    }
    return changesReq;
  }

  function openFeed() {
    if (state.changes === null) {
      showPanel("feed", '<h2 class="c-name">' + esc(t("feed_title")) + '</h2><p class="note">' + esc(t("loading")) + "</p>");
      loadChanges().then(function () {
        if (state.panel === "feed") openFeed();
      }, function () {
        if (state.panel === "feed") showPanel("feed", '<h2 class="c-name">' + esc(t("feed_title")) + '</h2><p class="note">' + esc(t("load_error")) + "</p>");
      });
      return;
    }
    var html = '<h2 class="c-name">' + esc(t("feed_title")) + "</h2>";
    html += '<div class="feed-links"><button type="button" class="link-btn" data-open="' + esc(absUrl("data/feed.xml")) + '">' + esc(t("rss_feed")) + " ↗</button>"
      + '<button type="button" class="link-btn" data-open="' + esc(absUrl("data/changes.json")) + '">JSON ↗</button></div>';
    // Число на кнопке — только заметные события за неделю (output.fresh_week). Показываем их
    // первыми и отдельно, иначе среди правок текста не найти, что именно посчитано
    var built = Date.parse(state.meta && state.meta.built_at) || Date.now();
    var isKey = function (c) { return c.strength !== "low" && Date.parse(c.at) > built - 7 * 864e5; };
    var key = state.changes.filter(isKey);
    var rest = state.changes.filter(function (c) { return !isKey(c); });
    var items = function (list) { return list.map(function (c) { return changeItem(c, true); }).join(""); };
    html += state.changes.length
      ? (key.length ? "<h3>" + esc(t("feed_key")) + " (" + key.length + ")</h3>" + items(key)
          + (rest.length ? "<h3>" + esc(t("feed_rest")) + "</h3>" : "") : "")
        + items(rest) + '<p class="note">' + esc(t("signal_note")) + "</p>"
      : '<p class="note">' + esc(t("feed_empty")) + "</p>";
    showPanel("feed", html);
  }

  // ---- поиск и список стран ----
  // Мелкие страны (Сингапур, Мальта, острова) на телефоне пальцем не попасть — нужен список
  function normalizeName(s) {
    return String(s).toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }

  function englishName(iso) {
    try {
      if (!regionNames.en) regionNames.en = new Intl.DisplayNames(["en"], { type: "region" });
      return regionNames.en.of(iso) || iso;
    } catch (e) { return iso; }
  }

  function listItems() {
    var q = normalizeName(state.query || "");
    var items = Object.keys(state.countries).map(function (iso) {
      var c = state.countries[iso];
      return { iso: iso, name: countryName(iso), level: levelFor(c) };
    }).filter(function (it) {
      return !q || normalizeName(it.name).indexOf(q) >= 0 || normalizeName(englishName(it.iso)).indexOf(q) >= 0
        || it.iso.toLowerCase() === q;
    });
    items.sort(function (a, b) {
      if (state.listSort === "risk") {
        var la = a.level === null || a.level === undefined ? -1 : a.level;
        var lb = b.level === null || b.level === undefined ? -1 : b.level;
        if (la !== lb) return lb - la;
      }
      return a.name.localeCompare(b.name, state.lang);
    });
    return items;
  }

  function renderListItems() {
    var items = listItems();
    var ul = document.getElementById("c-list");
    if (!ul) return;
    ul.innerHTML = items.length ? items.map(function (it) {
      var lv = it.level === null || it.level === undefined ? "none" : it.level;
      return '<li><button type="button" data-iso="' + esc(it.iso) + '"><i data-level="' + lv + '"></i><span>' + esc(it.name)
        + '</span><span class="lvl">' + esc(lv === "none" ? t("level_none") : t("level_" + lv)) + "</span></button></li>";
    }).join("") : '<li class="note">' + esc(t("search_empty")) + "</li>";
    Array.prototype.forEach.call(ul.querySelectorAll("button[data-iso]"), function (b) {
      b.addEventListener("click", function () { openCountry(b.dataset.iso); });
    });
  }

  function openList() {
    if (!state.listSort) state.listSort = "risk";
    var html = '<h2 class="c-name">' + esc(t("search_title")) + "</h2>"
      + '<input type="search" class="search-input" id="search-input" autocomplete="off" placeholder="' + esc(t("search_placeholder")) + '" value="' + esc(state.query || "") + '">'
      + '<div class="list-sort"><button type="button" data-sort="risk">' + esc(t("sort_risk")) + '</button><button type="button" data-sort="name">' + esc(t("sort_name")) + "</button></div>"
      + '<ul class="c-list" id="c-list"></ul>'
      + '<p class="note">' + esc(t(state.view === "max" ? "list_note_max" : "list_note")) + "</p>";
    var body = showPanel("list", html);
    var input = document.getElementById("search-input");
    input.addEventListener("input", function () { state.query = input.value; renderListItems(); });
    Array.prototype.forEach.call(body.querySelectorAll("[data-sort]"), function (b) {
      b.classList.toggle("on", b.dataset.sort === state.listSort);
      b.addEventListener("click", function () {
        state.listSort = b.dataset.sort;
        Array.prototype.forEach.call(body.querySelectorAll("[data-sort]"), function (o) { o.classList.toggle("on", o === b); });
        renderListItems();
      });
    });
    renderListItems();
  }

  // ---- «как это считается» ----
  function openAbout() {
    var meta = state.meta;
    var statusList = meta ? '<ul class="src-status">' + SOURCE_ORDER.filter(function (k) { return meta.sources[k]; }).map(function (k) {
      return "<li>" + (meta.sources[k].ok ? "✓ " : "⚠ ") + esc(t("src_" + k)) + (meta.sources[k].ok ? "" : " — " + esc(t("src_stale_short"))) + "</li>";
    }).join("") + "</ul>"
      + '<p class="note">' + esc(t("last_build")) + ": " + esc(new Date(meta.built_at).toLocaleString(state.lang)) + "</p>" : "";
    var points = ["about_what", "about_scale", "about_combined", "about_hatch", "about_bias", "about_changes", "about_green",
      "about_translation", "about_layers", "about_missing"];
    var html = '<div class="about"><h2 class="c-name">' + esc(t("about_title")) + "</h2>"
      + "<ul>" + points.map(function (k) { return "<li>" + esc(t(k)) + "</li>"; }).join("") + "</ul>"
      + "<h3>" + esc(t("about_sources_title")) + "</h3>" + statusList
      + "<h3>" + esc(t("about_data_title")) + "</h3><p>" + esc(t("about_data")) + "</p>"
      + '<div class="feed-links"><button type="button" class="link-btn" data-open="' + esc(absUrl("data/feed.xml")) + '">' + esc(t("rss_feed")) + " ↗</button>"
      + '<button type="button" class="link-btn" data-open="' + esc(absUrl("data/countries.json")) + '">countries.json ↗</button>'
      + '<button type="button" class="link-btn" data-open="https://github.com/Aytistx/threat-map">GitHub ↗</button></div>'
      + '<p class="note">' + esc(t("disclaimer")) + "</p></div>";
    showPanel("about", html);
  }

  // ---- поделиться ----
  // Бот с включённым Main Mini App: ссылка t.me/<бот>?startapp=XX открывает карту внутри Telegram
  var BOT_APP_URL = "https://t.me/triporskipbot";
  function siteLink(iso) { return absUrl(location.pathname.replace(/[^/]*$/, "")) + "#country=" + iso; }
  // Из Telegram делимся ссылкой на Mini App (откроется в Telegram), из браузера — на сайт:
  // у получателя в браузере может не быть Telegram
  // telegram-web-app.js создаёт объект и в обычном браузере (initData = ""), поэтому
  // «внутри Telegram» — только при непустом initData
  function inTelegram() { return !!(tg && tg.initData); }
  function countryLink(iso) { return inTelegram() ? BOT_APP_URL + "?startapp=" + iso : siteLink(iso); }

  function toast(text) {
    var el = document.getElementById("toast");
    el.textContent = text;
    el.classList.add("on");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { el.classList.remove("on"); }, 1800);
  }

  function shareCountry(iso) {
    var url = countryLink(iso);
    var text = t("share_text", { country: countryName(iso) });
    // В Telegram — штатное окно «переслать», в браузере — системное меню или копирование
    if (inTelegram() && tg.openTelegramLink) {
      tg.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(url) + "&text=" + encodeURIComponent(text));
      return;
    }
    if (navigator.share) {
      navigator.share({ title: "Trip or Skip", text: text, url: url }).catch(function () { /* отменили */ });
      return;
    }
    copyText(url);
  }

  function copyText(text) {
    var done = function () { toast(t("link_copied")); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { window.prompt("", text); });
    } else {
      window.prompt("", text);
    }
  }

  function countryHead(iso) {
    return '<div class="c-head"><h2 class="c-name">' + esc(countryName(iso)) + "</h2>"
      + '<button type="button" class="share-btn" data-share="' + esc(iso) + '">' + esc(t("share")) + "</button></div>"
      + followButton(iso);
  }

  // ---- история уровней ----
  // Полоса на каждый МИД: цвет — уровень, ширина — сколько времени он держался
  function historyBlock(c) {
    var h = c.history || {};
    var srcs = SOURCE_ORDER.filter(function (s) { return h[s] && h[s].length; });
    if (!srcs.length) return "";
    var t0 = Infinity, t1 = -Infinity, changed = false;
    srcs.forEach(function (s) {
      t0 = Math.min(t0, new Date(h[s][0].from).getTime());
      t1 = Math.max(t1, new Date(h[s][h[s].length - 1].to).getTime());
      if (h[s].length > 1) changed = true;
    });
    var span = Math.max(t1 - t0, 1);
    var rows = srcs.map(function (s) {
      var segs = h[s];
      var lead = (new Date(segs[0].from).getTime() - t0) / span * 100;
      var bars = (lead > 0.5 ? '<i class="hist-gap" style="width:' + lead + '%"></i>' : "")
        + segs.map(function (g) {
          var w = (new Date(g.to).getTime() - new Date(g.from).getTime()) / span * 100;
          var lv = g.level === null || g.level === undefined ? "none" : g.level;
          var tip = (lv === "none" ? t("level_none") : t("level_" + lv)) + ": " + formatDate(g.from) + " — " + formatDate(g.to);
          return '<i data-level="' + lv + '" style="width:' + w + '%" title="' + esc(tip) + '"></i>';
        }).join("");
      return '<div class="hist-row"><span>' + esc(t("src_" + s)) + '</span><div class="hist-bar">' + bars + "</div></div>";
    }).join("");
    var start = formatDate(new Date(t0).toISOString());
    return "<h3>" + esc(t("history_title")) + "</h3>" + '<div class="hist">' + rows
      + '<div class="hist-axis"><span></span><div><span>' + esc(start) + "</span><span>" + esc(t("history_now")) + "</span></div></div></div>"
      + (changed ? "" : '<p class="note">' + esc(t("history_no_changes", { date: start })) + "</p>");
  }

  // ---- районы внутри страны ----
  // Фразы самого МИДа о районах с другим уровнем; перевод — по умолчанию, оригинал — по кнопке
  // Фраз у МИДа бывает до 16 (UK по Мексике — 14): в карточке первые 6, остальные — по кнопке
  var REGIONS_SHOWN = 6;
  function regionsBlock(s) {
    if (!s.regions || !s.regions.length) return "";
    var anyTr = false;
    var items = s.regions.map(function (r, i) {
      var tr = r.tr && r.tr[state.lang];
      if (tr) anyTr = true;
      return "<li" + (i >= REGIONS_SHOWN ? " data-more hidden" : "") + '><span class="reg-level" data-level="' + r.level + '">' + esc(t("level_" + r.level)) + "</span>"
        + '<span class="reg-text" lang="' + state.lang + '"' + (tr ? "" : " hidden") + ">" + esc(tr || "") + "</span>"
        + '<span class="reg-text" lang="' + srcLang(s.src) + '"' + (tr ? " hidden" : "") + ">" + esc(r.text) + "</span></li>";
    }).join("");
    var more = s.regions.length - REGIONS_SHOWN;
    return '<div class="src-regions"><div class="src-regions-title">' + esc(t("regions_title")) + "</div><ul>" + items + "</ul>"
      + (more > 0 ? '<button type="button" class="link-btn" data-reg-more>' + esc(t("regions_more", { n: more })) + "</button>" : "")
      + '<div class="excerpt-note"><span>' + esc(t(anyTr ? "machine_translation" : "original_text")) + " · " + esc(t("regions_note")) + "</span>"
      + (anyTr ? '<button type="button" class="link-btn" data-reg-toggle>' + esc(t("show_original")) + "</button>" : "")
      + "</div></div>";
  }

  // ---- разногласия ----
  function worstLevel(s) {
    if (s.level === null || s.level === undefined) return null;
    return s.partial_level !== null && s.partial_level !== undefined ? Math.max(s.level, s.partial_level) : s.level;
  }

  // Кто строже всех и кто мягче — только если МИДы реально расходятся
  function spreadNote(c) {
    if (!c.spread) return "";
    var known = (c.sources || []).filter(function (s) { return worstLevel(s) !== null; });
    var hi = known.reduce(function (a, b) { return worstLevel(b) > worstLevel(a) ? b : a; });
    var lo = known.reduce(function (a, b) { return worstLevel(b) < worstLevel(a) ? b : a; });
    return '<p class="spread-note"><i style="background:' + SPREAD_COLORS[c.spread] + '"></i>'
      + esc(t("spread_card", {
        hi: t("level_" + worstLevel(hi)), hiSrc: t("src_" + hi.src),
        lo: t("level_" + worstLevel(lo)), loSrc: t("src_" + lo.src)
      })) + "</p>";
  }

  // ---- INFORM ----
  function fmtScore(v) { return v === null || v === undefined ? "—" : Number(v).toFixed(1); }

  function informBlock(iso) {
    if (!state.inform) return "";
    var s = state.inform.countries[iso];
    var html = "<h3>" + esc(t("inform_title")) + "</h3>";
    if (!s) return html + '<p class="note">' + esc(t("inform_no_data")) + "</p>";
    var ci = INFORM_CLASSES.indexOf(s.risk_class);
    html += '<div class="inform-head"><i style="background:' + INFORM_COLORS[ci] + '"></i><strong>'
      + esc(t("inform_c" + ci)) + "</strong> · " + esc(t("inform_score", { score: fmtScore(s.risk) }))
      + (s.rank ? " · " + esc(t("inform_rank", { rank: s.rank, total: Object.keys(state.inform.countries).length })) : "") + "</div>";
    html += '<div class="inform-dims">'
      + [["hazard", "inform_hazard"], ["vulnerability", "inform_vulnerability"], ["coping", "inform_coping"]].map(function (d) {
        var v = s[d[0]];
        return '<div><span>' + esc(t(d[1])) + "</span><b>" + fmtScore(v) + '</b><em style="width:' + (v ? v * 10 : 0) + '%"></em></div>';
      }).join("") + "</div>";
    html += '<p class="note">' + esc(t("inform_note")) + "</p>"
      + '<div class="chg-meta"><span>' + esc(t("inform_release", { release: state.inform.release })) + " · " + esc(state.inform.license) + "</span>"
      + '<button type="button" class="link-btn" data-open="' + esc(state.inform.page) + '">' + esc(t("inform_open")) + " ↗</button></div>";
    return html;
  }

  // ---- карточка страны ----
  // Детали карточки — отдельный файл на страну: грузим по клику, а не все сразу
  function loadDetail(iso) {
    if (!state.detailLoading) state.detailLoading = {};
    if (state.detailLoading[iso]) return;
    state.detailLoading[iso] = true;
    loadJson("data/country/" + iso + ".json").then(function (d) {
      state.details[iso] = d;
    }).catch(function () {
      state.detailErrors[iso] = true;
    }).then(function () {
      state.detailLoading[iso] = false;
      if (state.selected === iso) renderSheet(iso);
    });
  }

  // ---- карта районов (пилот: TR EG TH MX IN) ----
  // Провинции из фраз МИДов (config/districts.json, привязка вручную — эвристика).
  // Рисуются поверх страны, пока открыта её карточка и выбран слой МИДов
  function provinceName(iso, code) {
    var geo = state.admin1[iso];
    var f = geo && geo.features && geo.features.find(function (x) { return x.properties.code === code; });
    return f ? (f.properties.name[state.lang] || f.properties.name.en) : code;
  }

  function loadAdmin1(iso) {
    if (state.admin1[iso]) return;
    state.admin1[iso] = { loading: true };
    loadJson("data/admin1/" + iso + ".geojson").then(function (d) {
      state.admin1[iso] = d;
    }, function () {
      state.admin1[iso] = { failed: true };
    }).then(function () {
      if (state.selected === iso) renderSheet(iso);
    });
  }

  function clearDistricts() {
    if (state.districtLayer && state.map) state.map.removeLayer(state.districtLayer);
    state.districtLayer = null;
  }

  function syncDistricts() {
    clearDistricts();
    var iso = state.selected;
    var c = iso && state.details[iso];
    var d = c && c.districts;
    if (!d || !state.map || (state.view !== "consensus" && state.view !== "max")) return;
    var codes = Object.keys(d.provinces || {});
    if (!codes.length) return;
    var geo = state.admin1[iso];
    if (!geo) { loadAdmin1(iso); return; }
    if (!geo.features) return;
    var edge = getComputedStyle(document.documentElement).getPropertyValue("--land-edge").trim() || "#fff";
    state.districtLayer = L.geoJSON({ type: "FeatureCollection", features: geo.features.filter(function (f) {
      return d.provinces[f.properties.code];
    }) }, {
      style: function (f) {
        var p = d.provinces[f.properties.code];
        return { fillColor: p.part ? "url(#hatch-" + p.level + ")" : COLORS[p.level], fillOpacity: 0.95, color: edge, weight: 0.8, opacity: 1 };
      },
      onEachFeature: function (f, layer) {
        var p = d.provinces[f.properties.code];
        layer.bindTooltip(esc(provinceName(iso, f.properties.code)) + " — " + esc(t("level_" + p.level))
          + (p.part ? " (" + esc(t("district_part")) + ")" : ""), { sticky: true });
      }
    }).addTo(state.map);
  }

  function districtsBlock(iso, c) {
    var d = c.districts;
    if (!d) return "";
    var codes = Object.keys(d.provinces || {});
    if (!codes.length && !(d.stale && d.stale.length)) return "";
    var geo = state.admin1[iso];
    if (codes.length && !geo) loadAdmin1(iso);
    var html = "<h3>" + esc(t("districts_title")) + "</h3>";
    [3, 2, 1].forEach(function (lvl) {
      var here = codes.filter(function (k) { return d.provinces[k].level === lvl; })
        .sort(function (a, b) { return provinceName(iso, a).localeCompare(provinceName(iso, b), state.lang); });
      if (!here.length) return;
      html += '<div class="district-row"><span class="reg-level" data-level="' + lvl + '">' + esc(t("level_" + lvl)) + "</span> "
        + here.map(function (k) {
          var p = d.provinces[k];
          var who = p.by.filter(function (b) { return b.level === lvl; }).map(function (b) { return t("src_short_" + b.src); }).join(", ");
          return '<span class="district" title="' + esc(who) + '">' + (p.part ? "▨ " : "") + esc(provinceName(iso, k)) + "</span>";
        }).join(", ") + "</div>";
    });
    if (d.stale && d.stale.length) {
      html += '<p class="note">' + esc(t("districts_stale", { src: d.stale.map(function (s) { return t("src_short_" + s); }).join(", ") })) + "</p>";
    }
    html += '<p class="note">' + esc(t("districts_note", { date: formatDate(d.checked) })) + "</p>";
    return html;
  }

  function renderSheet(iso) {
    var c = state.details[iso];
    var body = document.getElementById("sheet-body");
    clearDistricts();
    var html = countryHead(iso);
    if (!c && state.countries[iso]) {
      html += '<p class="note">' + esc(t(state.detailErrors[iso] ? "load_error" : "loading")) + "</p>";
      body.innerHTML = html;
      bindShare(body);
      if (!state.detailErrors[iso]) loadDetail(iso);
      return;
    }
    if (!c) {
      html += '<p class="note">' + esc(t("no_data_country")) + "</p>" + gdacsBlock(iso) + informBlock(iso);
      body.innerHTML = html;
      bindChangeLinks(body);
      bindShare(body);
      return;
    }
    var lvl = c.consensus === null || c.consensus === undefined ? "none" : c.consensus;
    html += '<div class="meter" data-level="' + lvl + '"><span></span><span></span><span></span><span></span></div>';
    html += '<div class="c-level"><strong>' + esc(lvl === "none" ? t("level_none") : t("level_" + lvl)) + "</strong>"
      + "<small>" + esc(t("consensus_label")) + "</small></div>";
    if (c.known) html += '<p class="note">' + esc(t("agreement", { alarmed: c.alarmed, known: c.known })) + "</p>";
    if (c.max !== null && c.max !== c.consensus) {
      html += '<p class="note">' + esc(t("max_label")) + ": " + esc(t("level_" + c.max)) + "</p>";
    }
    html += '<p class="note">' + esc(t("heuristic_note")) + "</p>";
    html += spreadNote(c);
    if (c.partial) html += '<p class="partial">▨ ' + esc(t("partial_note")) + "</p>";

    if (c.tags && c.tags.length) {
      html += "<h3>" + esc(t("reasons")) + '</h3><div class="tags">'
        + c.tags.map(function (tag) { return '<span class="tag">' + esc(t("tag_" + tag)) + "</span>"; }).join("")
        + '</div><p class="note">' + esc(t("reasons_note")) + "</p>";
    }

    if (c.airspace) {
      html += "<h3>✈ " + esc(t("airspace_title")) + "</h3>"
        + '<p class="partial">' + esc(t("airspace_text")) + "</p>"
        + '<div class="chg-meta"><span>' + esc(c.airspace.title) + ", " + esc(formatDate(c.airspace.issued)) + "</span>"
        + '<button type="button" class="link-btn" data-open="' + esc(c.airspace.url) + '">' + esc(t("open_bulletin")) + " ↗</button></div>";
    }

    html += gdacsBlock(iso);
    html += informBlock(iso);

    html += districtsBlock(iso, c);
    html += historyBlock(c);

    if (c.changes && c.changes.length) {
      html += "<h3>" + esc(t("recent_changes")) + "</h3>"
        + c.changes.map(function (ch) { return changeItem(ch, false); }).join("");
    }

    html += "<h3>" + esc(t("sources")) + "</h3>";
    var sources = (c.sources || []).slice().sort(function (a, b) {
      return SOURCE_ORDER.indexOf(a.src) - SOURCE_ORDER.indexOf(b.src);
    });
    sources.forEach(function (s, i) {
      var sl = s.level === null || s.level === undefined ? "none" : s.level;
      var pl = s.partial_level === null || s.partial_level === undefined ? null : s.partial_level;
      // Предупреждение только по регионам (UK по Украине: страна 0, регионы 3) — крупно
      // показываем регионы, иначе «Обычные меры» читаются как оценка всей страны
      var regionsFirst = pl !== null && (sl === "none" || pl > sl);
      html += '<div class="src" data-level="' + (regionsFirst ? pl : sl) + '">'
        + '<div class="src-name">' + esc(t("src_" + s.src)) + "</div>";
      if (regionsFirst) {
        html += '<div class="src-level">▨ ' + esc(t("regional_level", { level: t("level_" + pl) })) + "</div>"
          + '<div class="note">' + esc(t("rest_level", { level: sl === "none" ? t("level_none") : t("level_" + sl) })) + "</div>";
      } else {
        html += '<div class="src-level">' + esc(sl === "none" ? t("level_none") : t("level_" + sl)) + "</div>";
      }
      html += '<div class="src-raw">' + esc(t("source_level")) + ": " + esc(s.raw) + "</div>";
      if (pl !== null && !regionsFirst) {
        html += '<div class="note">▨ ' + esc(t("regional_level", { level: t("level_" + pl) })) + "</div>";
      } else if (pl === null && s.has_partial) {
        html += '<div class="note">▨ ' + esc(t("partial_unknown")) + "</div>";
      }
      if (s.excerpt) {
        var origLang = srcLang(s.src);
        var tr = s.excerpt_tr && s.excerpt_tr[state.lang];
        // Перевод по умолчанию, оригинал — по кнопке; оба подписаны, чтобы не выдавать перевод за слова МИДа
        html += '<div class="excerpt" data-idx="' + i + '">'
          + (tr
            ? '<blockquote class="src-excerpt" lang="' + state.lang + '">' + esc(tr) + "</blockquote>"
              + '<blockquote class="src-excerpt" lang="' + origLang + '" hidden>' + esc(s.excerpt) + "</blockquote>"
              + '<div class="excerpt-note"><span>' + esc(t("machine_translation")) + "</span>"
              + '<button type="button" class="link-btn" data-toggle="' + i + '">' + esc(t("show_original")) + "</button></div>"
            : '<blockquote class="src-excerpt" lang="' + origLang + '">' + esc(s.excerpt) + "</blockquote>")
          + "</div>";
      } else if (s.state !== "no_risks") {
        html += '<div class="note">' + esc(t("no_excerpt")) + "</div>";
      }
      // Уровень 0 без оговорок: данные есть, просто рисков не выделено — иначе блок выглядит пустым
      if (s.state === "no_risks") html += '<div class="note src-calm">' + esc(t("src_no_risks")) + "</div>";
      html += regionsBlock(s);
      if (s.tags && s.tags.length) {
        html += '<div class="tags src-tags">' + s.tags.map(function (tag) {
          return '<span class="tag">' + esc(t("tag_" + tag)) + "</span>";
        }).join("") + "</div>";
      }
      html += '<div class="src-meta"><span>' + esc(t("updated")) + ": " + esc(formatDate(s.updated)) + "</span>"
        + '<button type="button" class="src-link" data-url-idx="' + i + '">' + esc(t("open_source")) + " ↗</button></div></div>";
    });
    (c.missing || []).forEach(function (m) {
      html += '<div class="src src-missing"><div class="src-name">' + esc(t("src_" + m.src)) + "</div>"
        + '<div class="note">' + esc(t(m.state === "stale" ? "src_stale" : "src_not_covered")) + "</div></div>";
    });
    if (c.consensus === 0) html += '<p class="note">' + esc(t("green_note")) + "</p>";
    html += '<div class="feed-links"><button type="button" class="link-btn" data-open="' + esc(absUrl("data/feed/" + iso + ".xml")) + '">'
      + esc(t("rss_country")) + " ↗</button>"
      + '<button type="button" class="link-btn" data-copy="' + esc(countryLink(iso)) + '">' + esc(t("copy_link")) + "</button></div>";
    body.innerHTML = html;
    syncDistricts();
    bindChangeLinks(body);
    bindShare(body);
    Array.prototype.forEach.call(body.querySelectorAll("[data-toggle]"), function (btn) {
      btn.addEventListener("click", function () {
        var box = btn.closest(".excerpt");
        var quotes = box.querySelectorAll("blockquote");
        var showingOriginal = !quotes[1].hidden;
        quotes[0].hidden = !showingOriginal;
        quotes[1].hidden = showingOriginal;
        btn.textContent = t(showingOriginal ? "show_original" : "show_translation");
        box.querySelector(".excerpt-note span").textContent = t(showingOriginal ? "machine_translation" : "original_text");
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-reg-more]"), function (btn) {
      btn.addEventListener("click", function () {
        Array.prototype.forEach.call(btn.closest(".src-regions").querySelectorAll("li[data-more]"), function (li) { li.hidden = false; });
        btn.remove();
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-reg-toggle]"), function (btn) {
      btn.addEventListener("click", function () {
        var box = btn.closest(".src-regions");
        var showingOriginal = btn.dataset.orig === "1";
        Array.prototype.forEach.call(box.querySelectorAll("li"), function (li) {
          var spans = li.querySelectorAll(".reg-text");
          // Пункт без перевода всегда показывает оригинал
          if (!spans[0].textContent) return;
          spans[0].hidden = !showingOriginal;
          spans[1].hidden = showingOriginal;
        });
        btn.dataset.orig = showingOriginal ? "0" : "1";
        btn.textContent = t(showingOriginal ? "show_original" : "show_translation");
        box.querySelector(".excerpt-note span").textContent =
          t(showingOriginal ? "machine_translation" : "original_text") + " · " + t("regions_note");
      });
    });
    Array.prototype.forEach.call(body.querySelectorAll(".src-link"), function (btn) {
      btn.addEventListener("click", function () { openLink(sources[Number(btn.dataset.urlIdx)].url); });
    });
  }

  function bindShare(root) {
    Array.prototype.forEach.call(root.querySelectorAll("[data-share]"), function (b) {
      b.addEventListener("click", function () { shareCountry(b.dataset.share); });
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-copy]"), function (b) {
      b.addEventListener("click", function () { copyText(b.dataset.copy); });
    });
    bindSubs(root);
  }

  // ---- подписки на страны (воркер Cloudflare, адрес — в worker.json) ----
  // Работают только внутри Telegram: личность подтверждает подписанный initData.
  // Срочные события бесплатно; Plus пока без оплаты — витрина и замер спроса (план 05.12)
  var subs = { url: null, me: null, busy: false };
  function subsEnabled() { return inTelegram() && !!subs.url && !!subs.me; }
  function isFollowed(iso) {
    return !!(subs.me && subs.me.subs.some(function (x) { return x.country === iso; }));
  }

  function subsApi(method, path, body) {
    var init = { method: method, headers: { authorization: "tma " + tg.initData } };
    if (body) {
      init.headers["content-type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    return fetch(subs.url + path, init).then(function (r) {
      return r.json().then(function (data) { return { status: r.status, data: data }; });
    });
  }

  function loadSubs() {
    if (!inTelegram() || !subs.url) return;
    subsApi("GET", "/api/me?lang=" + state.lang).then(function (res) {
      if (res.status !== 200) return;
      subs.me = res.data;
      document.getElementById("subs-btn").hidden = false;
      // Карточка могла открыться раньше ответа — дорисовываем кнопку «Следить»
      if (state.selected) renderSheet(state.selected);
    }).catch(function () { /* воркер недоступен — карта работает без подписок */ });
  }

  function followButton(iso) {
    if (!subsEnabled()) return "";
    var on = isFollowed(iso);
    // Отдельной строкой под названием: рядом с «Поделиться» длинные названия обрезались
    return '<div class="follow-row"><button type="button" class="share-btn follow-btn' + (on ? " on" : "") + '" data-follow="' + esc(iso)
      + '" aria-pressed="' + on + '">' + esc(t(on ? "following" : "follow")) + "</button></div>";
  }

  // Бот может писать человеку, только если тот разрешил: спрашиваем один раз штатным окном
  function ensureWrite(cb) {
    var u = tg.initDataUnsafe && tg.initDataUnsafe.user;
    if (u && u.allows_write_to_pm) { cb(true); return; }
    if (tg.requestWriteAccess) tg.requestWriteAccess(function (ok) { cb(!!ok); });
    else cb(false);
  }

  function afterSubs(res) {
    subs.busy = false;
    if (res.data && res.data.subs) subs.me = res.data;
    // Перерисовка не должна сдвигать карточку: браузер подкручивает её к кнопке под фокусом
    var body = document.getElementById("sheet-body");
    var top = body.scrollTop;
    if (state.selected) renderSheet(state.selected);
    else if (state.panel === "subs") openSubs();
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    body.scrollTop = top;
  }

  function toggleFollow(iso) {
    if (subs.busy) return;
    if (isFollowed(iso)) {
      subs.busy = true;
      subsApi("POST", "/api/unfollow", { country: iso }).then(afterSubs, function () { subs.busy = false; toast(t("subs_error")); });
      return;
    }
    ensureWrite(function (ok) {
      if (!ok) { toast(t("follow_need_write")); return; }
      subs.busy = true;
      subsApi("POST", "/api/follow", { country: iso, name: countryName(iso), lang: state.lang, write_ok: true }).then(function (res) {
        if (res.status === 409) { subs.busy = false; if (res.data.subs) subs.me.subs = res.data.subs; openSubs(true); return; }
        afterSubs(res);
        if (res.status === 200) {
          toast(t("follow_done"));
          if (tg.HapticFeedback) tg.HapticFeedback.notificationOccurred("success");
        } else toast(t("subs_error"));
      }, function () { subs.busy = false; toast(t("subs_error")); });
    });
  }

  function isPlus() { return !!(subs.me && subs.me.plan === "plus"); }

  // Нажатие на платную функцию: считаем (какая функция Plus нужнее) и открываем витрину
  function gate(feature) {
    subsApi("POST", "/api/click", { name: "gate_" + feature }).catch(function () { /* счётчик не критичен */ });
    openPlus();
  }

  function plusLabel(key) {
    return esc(t(key)) + (isPlus() ? "" : ' <span class="plus-tag">Plus</span>');
  }

  function openSubs(limitHit) {
    var me = subs.me;
    if (!me) return;
    var html = '<h2 class="c-name">' + esc(t("subs_title")) + "</h2>";
    if (isPlus()) {
      html += '<p class="plus-on">✓ ' + esc(me.plus_until ? t("plus_active_until", { date: me.plus_until.slice(0, 10) }) : t("plus_active")) + "</p>";
    }
    if (limitHit) html += '<p class="subs-limit">' + esc(t("subs_limit", { n: me.limit })) + "</p>";
    html += me.subs.length
      ? '<ul class="subs-list">' + me.subs.map(function (x) {
        return '<li><button type="button" class="link-btn subs-name" data-iso="' + esc(x.country) + '">' + esc(countryName(x.country)) + "</button>"
          + '<button type="button" class="share-btn" data-unfollow="' + esc(x.country) + '">' + esc(t("unfollow")) + "</button></li>";
      }).join("") + "</ul>"
      : '<p class="note">' + esc(t("subs_empty")) + "</p>";
    html += '<div class="subs-menu">'
      + '<button type="button" class="menu-btn" data-open="notif">🔔 ' + esc(t("ntfset_title")) + "</button>"
      + '<button type="button" class="menu-btn" data-open="trips">✈️ ' + plusLabel("trips_title") + "</button>"
      + '<button type="button" class="menu-btn" data-open="places">📍 ' + plusLabel("places_title") + "</button>"
      + '<button type="button" class="menu-btn" data-open="groups">👥 ' + plusLabel("groups_title") + "</button>"
      + "</div>";
    if (!isPlus()) {
      html += '<p class="note">' + esc(t("subs_free_note", { n: me.limit })) + "</p>"
        + '<button type="button" class="plus-btn" data-plus>' + esc(t("plus_button")) + "</button>";
    }
    html += '<p class="note">' + esc(t("subs_bot_note")) + "</p>";
    var body = showPanel("subs", html);
    Array.prototype.forEach.call(body.querySelectorAll(".subs-name"), function (b) {
      b.addEventListener("click", function () { openCountry(b.dataset.iso); });
    });
    var screens = { notif: openNotif, trips: openTrips, places: openPlaces, groups: openGroups };
    Array.prototype.forEach.call(body.querySelectorAll("[data-open]"), function (b) {
      b.addEventListener("click", function () { screens[b.dataset.open](); });
    });
    bindSubs(body);
  }

  function backButton() {
    return '<button type="button" class="link-btn back-btn" data-back>← ' + esc(t("subs_title")) + "</button>";
  }
  function bindBack(body) {
    var b = body.querySelector("[data-back]");
    if (b) b.addEventListener("click", function () { openSubs(false); });
  }

  // Ответ сервера на действие в экранах Plus: 402 — витрина, иначе обновить профиль и экран
  function plusAction(path, body, feature, reopen) {
    if (subs.busy) return;
    subs.busy = true;
    subsApi("POST", path, body).then(function (res) {
      subs.busy = false;
      if (res.status === 402) { gate(feature); return; }
      if (res.status !== 200) {
        // Понятная причина, если для кода ошибки есть строка (err_bad_dates и т.п.)
        var key = "err_" + (res.data && res.data.error);
        toast(t(key) !== key ? t(key) : t("subs_error"));
        return;
      }
      if (res.data && res.data.subs) subs.me = res.data;
      reopen(res.data);
    }, function () { subs.busy = false; toast(t("subs_error")); });
  }

  // ---- экран «Уведомления» ----
  var CAT_KEYS = ["urgent", "level_up", "level_down", "wording", "airspace", "disaster"];
  function openNotif() {
    var me = subs.me;
    var st = me.settings;
    var paid = me.paid_cats || [];
    var plus = isPlus();
    function row(id, checked, label, locked, hint) {
      return '<label class="set-row' + (locked ? " locked" : "") + '"><input type="checkbox" id="' + id + '"' + (checked && !locked ? " checked" : "") + (locked ? ' data-locked="1"' : "") + ">"
        + "<span>" + label + (hint ? '<small>' + esc(hint) + "</small>" : "") + "</span></label>";
    }
    var html = backButton() + '<h2 class="c-name">' + esc(t("ntfset_title")) + "</h2>"
      + '<h3 class="set-h">' + esc(t("set_what")) + "</h3>"
      + CAT_KEYS.map(function (c) {
        var locked = !plus && paid.indexOf(c) >= 0;
        return row("cat-" + c, st.cats[c], esc(t("cat_" + c)) + (locked ? ' <span class="plus-tag">Plus</span>' : ""), locked, c === "urgent" ? t("cat_urgent_hint") : "");
      }).join("")
      + row("set-weekly", st.weekly, esc(t("set_weekly")) + (plus ? "" : ' <span class="plus-tag">Plus</span>'), !plus, "")
      + '<h3 class="set-h">' + esc(t("set_sources")) + "</h3>"
      + '<p class="note">' + esc(t("set_sources_hint")) + "</p>"
      + '<div class="chips">' + SOURCE_ORDER.map(function (k) {
        var on = st.sources.length === 0 || st.sources.indexOf(k) >= 0;
        return '<label class="chip"><input type="checkbox" data-src="' + k + '"' + (on ? " checked" : "") + "><span>" + esc(t("src_short_" + k)) + "</span></label>";
      }).join("") + "</div>"
      + '<h3 class="set-h">' + esc(t("set_quiet")) + "</h3>"
      + row("q-on", st.quiet.on, esc(t("set_quiet_on")), false, "")
      + '<div class="set-hours"><label>' + esc(t("set_quiet_from")) + ' <select id="q-from">' + hours(st.quiet.from) + "</select></label>"
      + '<label>' + esc(t("set_quiet_to")) + ' <select id="q-to">' + hours(st.quiet.to) + "</select></label></div>"
      + row("q-urgent", st.quiet.urgent, esc(t("set_quiet_urgent")), false, "")
      + '<button type="button" class="plus-btn" id="set-save">' + esc(t("save")) + "</button>";
    var body = showPanel("notif", html);
    bindBack(body);
    Array.prototype.forEach.call(body.querySelectorAll("[data-locked]"), function (box) {
      box.addEventListener("click", function (e) { e.preventDefault(); gate(box.id === "set-weekly" ? "weekly" : "cat"); });
    });
    var urgent = document.getElementById("cat-urgent");
    urgent.addEventListener("change", function () {
      // Срочное отключить можно, но с предупреждением (решение 05.12)
      if (!urgent.checked) toast(t("cat_urgent_warn"));
    });
    document.getElementById("set-save").addEventListener("click", function () {
      var cats = {};
      CAT_KEYS.forEach(function (c) {
        var box = document.getElementById("cat-" + c);
        cats[c] = box.dataset.locked ? !!st.cats[c] : box.checked;
      });
      var srcBoxes = body.querySelectorAll("[data-src]");
      var chosen = Array.prototype.filter.call(srcBoxes, function (b) { return b.checked; }).map(function (b) { return b.dataset.src; });
      var settings = {
        cats: cats,
        weekly: plus ? document.getElementById("set-weekly").checked : !!st.weekly,
        // Все отмечены или ни одного — значит «все МИДы»
        sources: chosen.length === srcBoxes.length || chosen.length === 0 ? [] : chosen,
        quiet: {
          on: document.getElementById("q-on").checked,
          from: Number(document.getElementById("q-from").value),
          to: Number(document.getElementById("q-to").value),
          urgent: document.getElementById("q-urgent").checked,
        },
        tz: -new Date().getTimezoneOffset(),
      };
      subsApi("PUT", "/api/settings", { settings: settings }).then(function (res) {
        if (res.status !== 200) { toast(t("subs_error")); return; }
        subs.me = res.data;
        toast(t("saved"));
      }, function () { toast(t("subs_error")); });
    });
  }
  function hours(sel) {
    var out = "";
    for (var h = 0; h < 24; h++) out += '<option value="' + h + '"' + (h === sel ? " selected" : "") + ">" + (h < 10 ? "0" : "") + h + ":00</option>";
    return out;
  }

  function lockedScreen(panel, titleKey, introKey, feature) {
    var html = backButton() + '<h2 class="c-name">' + esc(t(titleKey)) + ' <span class="plus-tag">Plus</span></h2>'
      + '<p class="note">' + esc(t(introKey)) + "</p>"
      + '<button type="button" class="plus-btn" data-gate="' + feature + '">' + esc(t("plus_button")) + "</button>";
    var body = showPanel(panel, html);
    bindBack(body);
    body.querySelector("[data-gate]").addEventListener("click", function () { gate(feature); });
  }

  function allCountryOptions() {
    return Object.keys(state.countries).map(function (iso) { return [iso, countryName(iso)]; })
      .sort(function (a, b) { return a[1].localeCompare(b[1], state.lang); })
      .map(function (x) { return '<option value="' + esc(x[0]) + '">' + esc(x[1]) + "</option>"; }).join("");
  }

  // ---- поездки ----
  function openTrips() {
    if (!isPlus()) { lockedScreen("trips", "trips_title", "trips_intro", "trip"); return; }
    var me = subs.me;
    var picked = {};
    var today = new Date().toISOString().slice(0, 10);
    var html = backButton() + '<h2 class="c-name">' + esc(t("trips_title")) + "</h2>"
      + '<p class="note">' + esc(t("trips_intro")) + "</p>"
      + (me.trips.length ? '<ul class="subs-list">' + me.trips.map(function (tr) {
        return "<li><span>" + esc(Object.keys(tr.countries).map(countryName).join(", ")) + "<small>" + esc(tr.start + " – " + tr.end) + "</small></span>"
          + '<button type="button" class="share-btn" data-trip-del="' + tr.id + '">' + esc(t("unfollow")) + "</button></li>";
      }).join("") + "</ul>" : "")
      + '<h3 class="set-h">' + esc(t("trips_add")) + "</h3>"
      + '<div class="set-form"><select id="trip-country"><option value="">' + esc(t("trips_pick")) + "</option>" + allCountryOptions() + "</select>"
      + '<div class="chips" id="trip-chips"></div>'
      + '<div class="set-hours"><label>' + esc(t("trips_from")) + ' <input type="date" id="trip-start" min="' + today + '"></label>'
      + '<label>' + esc(t("trips_to")) + ' <input type="date" id="trip-end" min="' + today + '"></label></div>'
      + '<button type="button" class="plus-btn" id="trip-save">' + esc(t("trips_save")) + "</button></div>";
    var body = showPanel("trips", html);
    bindBack(body);
    var sel = document.getElementById("trip-country");
    function chips() {
      document.getElementById("trip-chips").innerHTML = Object.keys(picked).map(function (iso) {
        return '<button type="button" class="chip on" data-unpick="' + esc(iso) + '">' + esc(picked[iso]) + " ×</button>";
      }).join("");
      Array.prototype.forEach.call(body.querySelectorAll("[data-unpick]"), function (b) {
        b.addEventListener("click", function () { delete picked[b.dataset.unpick]; chips(); });
      });
    }
    sel.addEventListener("change", function () {
      if (sel.value) picked[sel.value] = countryName(sel.value);
      sel.value = "";
      chips();
    });
    document.getElementById("trip-save").addEventListener("click", function () {
      plusAction("/api/trips", {
        countries: picked,
        start: document.getElementById("trip-start").value,
        end: document.getElementById("trip-end").value,
        lang: state.lang,
      }, "trip", function () { toast(t("saved")); openTrips(); });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-trip-del]"), function (b) {
      b.addEventListener("click", function () { plusAction("/api/trips/delete", { id: Number(b.dataset.tripDel) }, "trip", openTrips); });
    });
  }

  // ---- районы и города ----
  function openPlaces() {
    if (!isPlus()) { lockedScreen("places", "places_title", "places_intro", "place"); return; }
    var me = subs.me;
    var html = backButton() + '<h2 class="c-name">' + esc(t("places_title")) + "</h2>"
      + '<p class="note">' + esc(t("places_intro")) + "</p>"
      + (me.places.length ? '<ul class="subs-list">' + me.places.map(function (p) {
        var lvl = p.last_level === null ? "" : p.last_level < 0 ? t("places_not_mentioned") : t("level_" + p.last_level);
        return "<li><span>" + esc(p.place + " · " + countryName(p.country)) + (lvl ? "<small>" + esc(lvl) + "</small>" : "") + "</span>"
          + '<button type="button" class="share-btn" data-place-del="' + esc(p.country) + "|" + esc(p.place) + '">' + esc(t("unfollow")) + "</button></li>";
      }).join("") + "</ul>" : "")
      + (me.subs.length
        ? '<h3 class="set-h">' + esc(t("places_add")) + "</h3>"
          + '<div class="set-form"><select id="place-country">' + me.subs.map(function (x) {
            return '<option value="' + esc(x.country) + '">' + esc(countryName(x.country)) + "</option>";
          }).join("") + "</select>"
          + '<input type="text" class="search-input" id="place-name" maxlength="40" placeholder="' + esc(t("places_placeholder")) + '">'
          + '<button type="button" class="plus-btn" id="place-save">' + esc(t("places_save")) + "</button></div>"
        : '<p class="note">' + esc(t("places_need_country")) + "</p>")
      + '<p class="note">' + esc(t("places_heuristic")) + "</p>";
    var body = showPanel("places", html);
    bindBack(body);
    var save = document.getElementById("place-save");
    if (save) save.addEventListener("click", function () {
      plusAction("/api/places", {
        country: document.getElementById("place-country").value,
        place: document.getElementById("place-name").value,
      }, "place", function () { toast(t("saved")); openPlaces(); });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-place-del]"), function (b) {
      var parts = b.dataset.placeDel.split("|");
      b.addEventListener("click", function () { plusAction("/api/places/delete", { country: parts[0], place: parts.slice(1).join("|") }, "place", openPlaces); });
    });
  }

  // ---- группы ----
  function openGroups(code) {
    if (!isPlus()) { lockedScreen("groups", "groups_title", "groups_intro", "group"); return; }
    var me = subs.me;
    var html = backButton() + '<h2 class="c-name">' + esc(t("groups_title")) + "</h2>"
      + '<p class="note">' + esc(t("groups_intro")) + "</p>"
      + (me.groups.length ? '<ul class="subs-list">' + me.groups.map(function (g) {
        return "<li><span>" + esc(g.title || t("groups_untitled")) + "</span>"
          + '<button type="button" class="share-btn" data-group-del="' + g.group_id + '">' + esc(t("unfollow")) + "</button></li>";
      }).join("") + "</ul>" : "")
      + (code
        ? '<ol class="steps"><li>' + esc(t("groups_step1")) + "</li><li>" + esc(t("groups_step2")) + '</li></ol><div class="code-box">/connect ' + esc(code) + "</div>"
          + '<button type="button" class="share-btn" data-copy="/connect ' + esc(code) + '">' + esc(t("copy_link")) + "</button>"
          + '<p class="note">' + esc(t("groups_code_ttl")) + "</p>"
        : '<button type="button" class="plus-btn" id="group-code">' + esc(t("groups_get_code")) + "</button>");
    var body = showPanel("groups", html);
    bindBack(body);
    var btn = document.getElementById("group-code");
    if (btn) btn.addEventListener("click", function () {
      plusAction("/api/groups/code", {}, "group", function (data) { openGroups(data.code); });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-group-del]"), function (b) {
      b.addEventListener("click", function () { plusAction("/api/groups/delete", { group_id: Number(b.dataset.groupDel) }, "group", function () { openGroups(); }); });
    });
    Array.prototype.forEach.call(body.querySelectorAll("[data-copy]"), function (b) {
      b.addEventListener("click", function () { copyText(b.dataset.copy); });
    });
  }

  var PLUS_FEATURES = ["plus_f1", "plus_f2", "plus_f3", "plus_f4", "plus_f5", "plus_f6", "plus_f7", "plus_f8"];
  function openPlus() {
    var me = subs.me || {};
    var waiting = me.notify_me;
    var pay = me.payments || {};
    var actions = isPlus()
      ? '<p class="plus-on">✓ ' + esc(me.plus_until ? t("plus_active_until", { date: me.plus_until.slice(0, 10) }) : t("plus_active")) + "</p>"
      : pay.enabled
        ? '<button type="button" class="plus-btn" data-buy>' + esc(t("plus_buy", { n: pay.stars, days: pay.days })) + "</button>"
        : '<button type="button" class="plus-btn" disabled>' + esc(t("plus_soon")) + "</button>"
          + '<button type="button" class="share-btn" data-notify-me' + (waiting ? " disabled" : "") + ">"
          + esc(t(waiting ? "plus_notify_done" : "plus_notify")) + "</button>";
    var html = (subs.me ? backButton() : "") + '<h2 class="c-name">' + esc(t("plus_title")) + "</h2>"
      + '<p class="note">' + esc(t("plus_intro")) + "</p>"
      + '<ul class="plus-list">' + PLUS_FEATURES.map(function (k) { return "<li>" + esc(t(k)) + "</li>"; }).join("") + "</ul>"
      + '<div class="plus-actions">' + actions + "</div>"
      + '<p class="note">' + esc(t("plus_free_note")) + "</p>";
    var body = showPanel("plus", html);
    bindBack(body);
    bindSubs(body);
    var buy = body.querySelector("[data-buy]");
    if (buy) buy.addEventListener("click", function () {
      buy.disabled = true;
      subsApi("POST", "/api/invoice", {}).then(function (res) {
        buy.disabled = false;
        if (res.status !== 200 || !tg.openInvoice) { toast(t("subs_error")); return; }
        tg.openInvoice(res.data.link, function (status) {
          // Оплату подтверждает бот (successful_payment) — перечитываем профиль чуть позже
          if (status === "paid") setTimeout(function () { loadSubs(); openSubs(false); }, 2500);
        });
      }, function () { buy.disabled = false; toast(t("subs_error")); });
    });
  }

  function bindSubs(root) {
    Array.prototype.forEach.call(root.querySelectorAll("[data-follow]"), function (b) {
      b.addEventListener("click", function () { toggleFollow(b.dataset.follow); });
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-unfollow]"), function (b) {
      b.addEventListener("click", function () {
        if (subs.busy) return;
        subs.busy = true;
        subsApi("POST", "/api/unfollow", { country: b.dataset.unfollow }).then(afterSubs, function () { subs.busy = false; toast(t("subs_error")); });
      });
    });
    // Главный показатель спроса — каждое нажатие «Оформить подписку»
    Array.prototype.forEach.call(root.querySelectorAll("[data-plus]"), function (b) {
      b.addEventListener("click", function () {
        subsApi("POST", "/api/click", { name: "subscribe" }).catch(function () { /* счётчик не критичен */ });
        openPlus();
      });
    });
    Array.prototype.forEach.call(root.querySelectorAll("[data-notify-me]"), function (b) {
      b.addEventListener("click", function () {
        b.disabled = true;
        subsApi("POST", "/api/click", { name: "notify_me" }).then(function (res) {
          if (res.status !== 200) { b.disabled = false; toast(t("subs_error")); return; }
          subs.me.notify_me = true;
          b.textContent = t("plus_notify_done");
        }, function () { b.disabled = false; toast(t("subs_error")); });
      });
    });
  }

  function openLink(url) {
    // Ссылки только на страницы МИДов из данных; в Telegram — внешний браузер
    if (!/^https:\/\//.test(url)) return;
    if (tg && tg.openLink) tg.openLink(url); else window.open(url, "_blank", "noopener");
  }

  function openCountry(iso) {
    state.panel = null;
    state.detailErrors[iso] = false;  // повторное открытие — новая попытка загрузки
    state.selected = iso;
    renderSheet(iso);
    var sheet = document.getElementById("sheet");
    sheet.classList.add("open");
    sheet.setAttribute("aria-hidden", "false");
    if (state.layer) state.layer.setStyle(styleFor);
    focusCountry(iso, sheet);
    try { history.replaceState(null, "", "#country=" + iso); } catch (e) { /* file:// */ }
    if (tg && tg.HapticFeedback) tg.HapticFeedback.selectionChanged();
  }

  // Рамка страны. У Фиджи, Кирибати, США (Алеутские о-ва) части лежат по обе стороны
  // линии перемены дат — общая рамка тянется через весь мир, и карта отдалялась до мира.
  // Тогда берём рамку самого большого по площади рамки полигона: главный остров / материк
  function countryBounds(layers) {
    var all = L.featureGroup(layers).getBounds();
    if (all.getEast() - all.getWest() <= 180) return all;
    var best = null, bestArea = -1;
    layers.forEach(function (layer) {
      var latlngs = layer.getLatLngs();
      // MultiPolygon → [[[кольцо]]], Polygon → [[кольцо]]: берём внешние кольца
      var polys = Array.isArray(latlngs[0]) && Array.isArray(latlngs[0][0]) ? latlngs : [latlngs];
      polys.forEach(function (poly) {
        var b = L.latLngBounds(poly[0]);
        var area = (b.getEast() - b.getWest()) * (b.getNorth() - b.getSouth());
        if (area > bestArea) { bestArea = area; best = b; }
      });
    });
    return best || all;
  }

  // Сдвигаем карту так, чтобы страна была видна над карточкой, а не под ней
  function focusCountry(iso, sheet) {
    var layers = state.layersByIso[iso];
    if (!state.map || !layers || !layers.length) return;
    var bounds = countryBounds(layers);
    var sheetHeight = Math.min(sheet.offsetHeight || 0, window.innerHeight * 0.78);
    state.map.fitBounds(bounds, {
      paddingTopLeft: [20, 20], paddingBottomRight: [20, sheetHeight + 20], maxZoom: 5, animate: true
    });
  }

  function openFromHash() {
    var m = /country=([A-Z]{2})/.exec(location.hash);
    if (m && m[1] !== state.selected) openCountry(m[1]);
  }

  // Ссылка t.me/<бот>?startapp=TR открывает Mini App с параметром — сразу на нужной стране.
  // TR_seo — то же со страницы для поисковиков: метку читает воркер из подписанного initData
  function openFromStartParam() {
    var p = tg && tg.initDataUnsafe && tg.initDataUnsafe.start_param;
    var m = p && /^([A-Za-z]{2})(?:_[a-z]{2,16})?$/.exec(p);
    if (m && !/country=/.test(location.hash)) openCountry(m[1].toUpperCase());
  }

  function closeSheet() {
    state.selected = null;
    state.panel = null;
    clearDistricts();
    var sheet = document.getElementById("sheet");
    sheet.classList.remove("open");
    sheet.setAttribute("aria-hidden", "true");
    if (state.layer) state.layer.setStyle(styleFor);
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) { /* file:// */ }
  }

  // ---- статичные подписи ----
  function applyTexts() {
    document.documentElement.lang = state.lang;
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n]"), function (el) {
      el.textContent = t(el.dataset.i18n);
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-i18n-label]"), function (el) {
      el.setAttribute("aria-label", t(el.dataset.i18nLabel));
      el.title = t(el.dataset.i18nLabel);
    });
    document.getElementById("lang").value = state.lang;
    document.getElementById("layer").value = state.view;
    var legend = state.view === "gdacs" ? gdacsLegend() : state.view === "inform" ? informLegend() : state.view === "spread" ? spreadLegend() : '<div class="scale"><span></span><span></span><span></span><span></span></div>'
      + '<div class="scale-labels">' + [0, 1, 2, 3].map(function (l) { return "<span>" + esc(t("level_" + l)) + "</span>"; }).join("") + "</div>"
      + '<div class="scale-extra"><span><i style="background:' + COLORS.none + '"></i>' + esc(t("level_none")) + "</span>"
      + '<span><svg width="10" height="10" style="vertical-align:-1px;margin-right:4px"><rect width="10" height="10" fill="url(#hatch-2)"/></svg>'
      + esc(t("legend_partial")) + "</span></div>";
    document.getElementById("legend").innerHTML = legend;
    renderFooter();
    if (state.selected) renderSheet(state.selected);
    else if (state.panel === "feed") openFeed();
    else if (state.panel === "list") openList();
    else if (state.panel === "about") openAbout();
    else if (state.panel === "subs") openSubs();
    else if (state.panel === "plus") openPlus();
    else if (state.panel === "notif") openNotif();
    else if (state.panel === "trips") openTrips();
    else if (state.panel === "places") openPlaces();
    else if (state.panel === "groups") openGroups();
  }

  function informLegend() {
    return '<div class="legend-title">' + esc(t("inform_legend")) + "</div>"
      + '<div class="scale scale5">' + INFORM_COLORS.map(function (c) { return '<span style="background:' + c + '"></span>'; }).join("") + "</div>"
      + '<div class="scale-labels scale5">' + INFORM_CLASSES.map(function (_, i) { return "<span>" + esc(t("inform_c" + i)) + "</span>"; }).join("") + "</div>"
      + '<div class="scale-extra"><span><i style="background:' + COLORS.none + '"></i>' + esc(t("level_none")) + "</span>"
      + "<span>" + esc(t("inform_legend_note")) + "</span></div>";
  }

  function spreadLegend() {
    return '<div class="legend-title">' + esc(t("spread_legend")) + "</div>"
      + '<div class="scale">' + SPREAD_COLORS.map(function (c) { return '<span style="background:' + c + '"></span>'; }).join("") + "</div>"
      + '<div class="scale-labels">' + [0, 1, 2, 3].map(function (i) { return "<span>" + esc(t("spread_" + i)) + "</span>"; }).join("") + "</div>"
      + '<div class="scale-extra"><span><i style="background:' + COLORS.none + '"></i>' + esc(t("spread_none")) + "</span>"
      + "<span>" + esc(t("spread_note")) + "</span></div>";
  }

  function gdacsLegend() {
    return '<div class="legend-title">' + esc(t("gdacs_legend")) + "</div>"
      + '<div class="scale-extra gdacs-legend">' + ["Green", "Orange", "Red"].map(function (a) {
        return '<span><i style="background:' + GDACS_COLORS[a] + ';border-radius:50%"></i>' + esc(t("gdacs_alert_" + a)) + "</span>";
      }).join("") + "</div>"
      + '<div class="scale-extra"><span>' + esc(t("gdacs_note")) + "</span></div>";
  }

  function gdacsEventsFor(iso) {
    return state.gdacs ? state.gdacs.events.filter(function (e) {
      return (e.countries || [e.country]).indexOf(iso) >= 0;
    }) : [];
  }

  function gdacsItem(e) {
    var dates = [e.start, e.end].filter(Boolean).map(formatDate).join(" — ");
    return '<div class="chg"><span class="chg-dot" style="background:' + GDACS_COLORS[e.alert] + '"></span><div>'
      + '<div class="chg-text"><b>' + esc(t("gdacs_type_" + e.type)) + "</b> · " + esc(t("gdacs_alert_" + e.alert)) + "</div>"
      + (e.countries_text ? '<div class="note">' + esc(e.countries_text) + "</div>" : "")
      + '<div class="chg-meta"><span>' + esc(dates) + (e.current ? " · " + esc(t("gdacs_current")) : "") + "</span>"
      + '<button type="button" class="link-btn" data-open="' + esc(e.url) + '">GDACS ↗</button></div></div></div>';
  }

  function gdacsBlock(iso) {
    var list = gdacsEventsFor(iso);
    if (!list.length) return "";
    return "<h3>" + esc(t("gdacs_title")) + "</h3>" + list.map(gdacsItem).join("")
      + '<p class="note">' + esc(t("gdacs_note")) + " · " + esc(state.gdacs.license) + "</p>";
  }

  // Точки событий — только на слое «Бедствия»: на картах МИДов они бы спорили с цветом стран
  function syncGdacsMarkers() {
    if (!state.map || !state.gdacs) return;
    if (!state.gdacsLayer) {
      state.gdacsLayer = L.layerGroup(state.gdacs.events.slice().reverse().map(function (e) {
        return L.circleMarker([e.lat, e.lon], {
          radius: GDACS_RADIUS[e.alert], color: "#fff", weight: 1, fillColor: GDACS_COLORS[e.alert], fillOpacity: 0.9
        }).on("click", function () { if (e.country) openCountry(e.country); });
      }));
    }
    if (state.view === "gdacs") state.gdacsLayer.addTo(state.map); else state.gdacsLayer.remove();
  }

  function setView(view) {
    state.view = view;
    syncGdacsMarkers();
    document.getElementById("layer").closest(".layer-pick").classList.toggle("on", view !== "consensus");
    if (state.layer) state.layer.setStyle(styleFor);
    applyTexts();
  }

  function renderFooter() {
    var meta = state.meta;
    document.getElementById("foot-build").textContent = meta
      ? t("last_build") + ": " + new Date(meta.built_at).toLocaleString(state.lang) : "";
    var stale = meta ? Object.keys(meta.sources).filter(function (k) { return !meta.sources[k].ok; }) : [];
    document.getElementById("foot-stale").textContent = stale.length
      ? "⚠ " + t("stale_sources") + ": " + stale.map(function (k) { return t("src_" + k); }).join(", ") : "";
  }

  function bindControls() {
    document.getElementById("lang").addEventListener("change", function (e) {
      state.lang = e.target.value;
      storageSet("tm_lang", state.lang);
      applyTexts();
    });
    document.getElementById("layer").addEventListener("change", function (e) { setView(e.target.value); });
    document.getElementById("sheet-close").addEventListener("click", closeSheet);
    document.getElementById("feed-btn").addEventListener("click", openFeed);
    document.getElementById("search-btn").addEventListener("click", openList);
    document.getElementById("about-btn").addEventListener("click", openAbout);
    document.getElementById("subs-btn").addEventListener("click", function () { openSubs(false); });

  }

  function loadJson(path) {
    return fetch(path, { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error(path + ": " + r.status);
      return r.json();
    });
  }

  function showMessage(text) {
    var el = document.getElementById("center-msg");
    if (!el) {
      el = document.createElement("div");
      el.id = "center-msg";
      el.className = "center-msg";
      document.body.appendChild(el);
    }
    el.textContent = text;
  }

  function applyTheme() {
    var dark = tg && tg.colorScheme
      ? tg.colorScheme === "dark"
      : window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    COLORS.none = dark ? "#4a5563" : "#a0a8b2";
  }

  // Сетка меридианов и параллелей через 30° — «атласный» фон вместо тайлов
  function graticule() {
    var lines = [];
    for (var lon = -180; lon <= 180; lon += 30) {
      var mer = [];
      for (var lat = -85; lat <= 85; lat += 5) mer.push([lon, lat]);
      lines.push(mer);
    }
    for (var la = -60; la <= 60; la += 30) lines.push([[-180, la], [180, la]]);
    return { type: "Feature", properties: {}, geometry: { type: "MultiLineString", coordinates: lines } };
  }

  function init() {
    if (tg) {
      tg.ready(); tg.expand();
      if (inTelegram()) document.documentElement.classList.add("in-telegram");
      if (tg.onEvent) tg.onEvent("themeChanged", function () { applyTheme(); buildHatches(); if (state.layer) state.layer.setStyle(styleFor); });
    }
    applyTheme();
    state.lang = detectLang();
    buildHatches();
    bindControls();
    applyTexts();
    showMessage(t("loading"));

    var map = state.map = L.map("map", { worldCopyJump: true, minZoom: 1, maxZoom: 7, zoomSnap: 0.5, attributionControl: true })
      .setView([30, 15], 2);
    map.attributionControl.setPrefix(false).addAttribution("Borders: Natural Earth");
    L.geoJSON(graticule(), {
      interactive: false,
      style: function () {
        return { color: getComputedStyle(document.documentElement).getPropertyValue("--grid").trim() || "#8aa", weight: 1, dashArray: "2 4" };
      }
    }).addTo(map);

    loadJson("data/gdacs.json").then(function (d) {
      state.gdacs = d;
      var opt = document.querySelector('#layer option[value="gdacs"]');
      opt.hidden = false; opt.disabled = false;
      syncGdacsMarkers();
      if (state.selected) renderSheet(state.selected);
    }).catch(function () { /* слоя нет */ });
    // Подписки: worker.json появляется после первого деплоя воркера (deploy-worker.yml)
    if (inTelegram()) {
      loadJson("worker.json").then(function (w) {
        if (w && /^https:\/\//.test(w.url)) { subs.url = w.url.replace(/\/$/, ""); loadSubs(); }
      }).catch(function () { /* воркера ещё нет */ });
    }
    // INFORM — дополнительный слой: без него карта МИДов работает как раньше
    loadJson("data/inform.json").then(function (d) {
      state.inform = d;
      var opt = document.querySelector('#layer option[value="inform"]');
      opt.hidden = false; opt.disabled = false;
      if (state.selected) renderSheet(state.selected);
    }).catch(function () { /* слоя нет */ });
    Promise.all([loadJson("data/world.geojson"), loadJson("data/countries.json"), loadJson("data/meta.json")])
      .then(function (res) {
        state.countries = res[1].countries || {};
        state.meta = res[2];
        // Число заметных изменений за неделю считает сборка (output.fresh_week)
        var fresh = state.meta && state.meta.feed && state.meta.feed.fresh_week;
        if (fresh) document.getElementById("feed-btn").dataset.count = fresh;
        state.layer = L.geoJSON(res[0], {
          style: styleFor,
          onEachFeature: function (feature, layer) {
            var iso = feature.properties.iso;
            (state.layersByIso[iso] = state.layersByIso[iso] || []).push(layer);
            layer.on("click", function () { openCountry(iso); });
          }
        }).addTo(map);
        showMessage("");
        renderFooter();
        openFromStartParam();
        openFromHash();
        // Ссылка из уведомления бота может сменить только #country=…, без перезагрузки
        window.addEventListener("hashchange", openFromHash);
      })
      .catch(function (err) {
        console.error(err);
        showMessage(t("load_error"));
      });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
