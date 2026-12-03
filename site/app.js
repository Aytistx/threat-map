// Карта: статичные JSON из data/, без сборщика и без тайлов.
(function () {
  "use strict";

  var LANGS = ["en", "ru", "uk"];
  var COLORS = { 0: "#2f9e5f", 1: "#e0b52c", 2: "#e5772b", 3: "#cf3434", none: "#a3a8b0" };
  var SOURCE_ORDER = ["us", "uk", "de", "ca"];
  var tg = window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.initData !== undefined
    ? window.Telegram.WebApp : null;

  var state = { lang: "en", mode: "consensus", countries: {}, meta: null, layer: null, selected: null,
    map: null, layersByIso: {} };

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

  function levelBadge(level) {
    var cls = level === null || level === undefined ? "bn" : "b" + level;
    var label = level === null || level === undefined ? t("level_none") : t("level_" + level);
    return '<span class="badge ' + cls + '">' + esc(label) + "</span>";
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
    return state.mode === "max" ? c.max : c.consensus;
  }

  function styleFor(feature) {
    var c = state.countries[feature.properties.iso];
    var level = levelFor(c);
    var key = level === null || level === undefined ? "none" : String(level);
    var fill = c && c.partial ? "url(#hatch-" + key + ")" : COLORS[key];
    var selected = state.selected === feature.properties.iso;
    return {
      fillColor: fill, fillOpacity: c ? 0.9 : 0.35,
      color: selected ? "#111" : "#ffffff", weight: selected ? 2 : 0.6, opacity: 1
    };
  }

  // ---- карточка страны ----
  function renderSheet(iso) {
    var c = state.countries[iso];
    var body = document.getElementById("sheet-body");
    var html = '<h2 class="c-name">' + esc(countryName(iso)) + "</h2>";
    if (!c) {
      html += '<p class="note">' + esc(t("no_data_country")) + "</p>";
      body.innerHTML = html;
      return;
    }
    html += '<div class="c-level">' + esc(t("consensus_label")) + ": " + levelBadge(c.consensus) + "</div>";
    html += '<p class="note">' + esc(t("heuristic_note")) + "</p>";
    if (c.max !== null && c.max !== c.consensus) {
      html += '<div class="c-level">' + esc(t("max_label")) + ": " + levelBadge(c.max) + "</div>";
    }
    if (c.known) html += '<p class="note">' + esc(t("agreement", { alarmed: c.alarmed, known: c.known })) + "</p>";
    if (c.partial) html += '<p class="partial">▨ ' + esc(t("partial_note")) + "</p>";

    if (c.tags && c.tags.length) {
      html += "<h3>" + esc(t("reasons")) + '</h3><div class="tags">'
        + c.tags.map(function (tag) { return '<span class="tag">' + esc(t("tag_" + tag)) + "</span>"; }).join("")
        + '</div><p class="note">' + esc(t("reasons_note")) + "</p>";
    }

    html += "<h3>" + esc(t("sources")) + "</h3>";
    var sources = (c.sources || []).slice().sort(function (a, b) {
      return SOURCE_ORDER.indexOf(a.src) - SOURCE_ORDER.indexOf(b.src);
    });
    sources.forEach(function (s, i) {
      html += '<div class="src">'
        + '<div class="src-head"><span class="src-name">' + esc(t("src_" + s.src)) + "</span>" + levelBadge(s.level) + "</div>"
        + '<div class="src-raw"><span class="note">' + esc(t("source_level")) + ":</span> " + esc(s.raw) + "</div>";
      if (s.partial_level !== null && s.partial_level !== undefined) {
        html += '<div class="note">▨ ' + esc(t("regional_level", { level: t("level_" + s.partial_level) })) + "</div>";
      } else if (s.has_partial) {
        html += '<div class="note">▨ ' + esc(t("partial_unknown")) + "</div>";
      }
      html += s.excerpt
        ? '<div class="note">' + esc(t("excerpt_label")) + ':</div><div class="src-excerpt" lang="' + (s.src === "de" ? "de" : "en") + '">' + esc(s.excerpt) + "</div>"
        : '<div class="note">' + esc(t("no_excerpt")) + "</div>";
      if (s.tags && s.tags.length) {
        html += '<div class="tags src-tags">' + s.tags.map(function (tag) {
          return '<span class="tag">' + esc(t("tag_" + tag)) + "</span>";
        }).join("") + "</div>";
      }
      html += '<div class="src-meta"><span>' + esc(t("updated")) + ": " + esc(formatDate(s.updated)) + "</span>"
        + '<button type="button" class="src-link" data-url-idx="' + i + '">' + esc(t("open_source")) + " ↗</button></div></div>";
    });
    body.innerHTML = html;
    Array.prototype.forEach.call(body.querySelectorAll(".src-link"), function (btn) {
      btn.addEventListener("click", function () { openLink(sources[Number(btn.dataset.urlIdx)].url); });
    });
  }

  function openLink(url) {
    // Ссылки только на страницы МИДов из данных; в Telegram — внешний браузер
    if (!/^https:\/\//.test(url)) return;
    if (tg && tg.openLink) tg.openLink(url); else window.open(url, "_blank", "noopener");
  }

  function openCountry(iso) {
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

  // Сдвигаем карту так, чтобы страна была видна над карточкой, а не под ней
  function focusCountry(iso, sheet) {
    var layers = state.layersByIso[iso];
    if (!state.map || !layers || !layers.length) return;
    var bounds = L.featureGroup(layers).getBounds();
    var sheetHeight = Math.min(sheet.offsetHeight || 0, window.innerHeight * 0.78);
    state.map.fitBounds(bounds, {
      paddingTopLeft: [20, 20], paddingBottomRight: [20, sheetHeight + 20], maxZoom: 5, animate: true
    });
  }

  function closeSheet() {
    state.selected = null;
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
    Array.prototype.forEach.call(document.querySelectorAll("#lang button"), function (b) {
      b.classList.toggle("on", b.dataset.lang === state.lang);
    });
    var legend = [0, 1, 2, 3].map(function (l) {
      return '<div><span class="sw" style="background:' + COLORS[l] + '"></span>' + esc(t("level_" + l)) + "</div>";
    }).join("");
    legend += '<div><span class="sw" style="background:' + COLORS.none + '"></span>' + esc(t("level_none")) + "</div>";
    legend += '<div><svg class="sw" viewBox="0 0 12 12"><rect width="12" height="12" fill="url(#hatch-2)"/></svg>' + esc(t("legend_partial")) + "</div>";
    document.getElementById("legend").innerHTML = legend;
    renderFooter();
    if (state.selected) renderSheet(state.selected);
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
    Array.prototype.forEach.call(document.querySelectorAll("#lang button"), function (b) {
      b.addEventListener("click", function () {
        state.lang = b.dataset.lang;
        storageSet("tm_lang", state.lang);
        applyTexts();
      });
    });
    Array.prototype.forEach.call(document.querySelectorAll("#mode button"), function (b) {
      b.addEventListener("click", function () {
        state.mode = b.dataset.mode;
        Array.prototype.forEach.call(document.querySelectorAll("#mode button"), function (x) {
          x.classList.toggle("on", x === b);
        });
        if (state.layer) state.layer.setStyle(styleFor);
      });
    });
    document.getElementById("sheet-close").addEventListener("click", closeSheet);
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

  function init() {
    if (tg) { tg.ready(); tg.expand(); }
    state.lang = detectLang();
    buildHatches();
    bindControls();
    applyTexts();
    showMessage(t("loading"));

    var map = state.map = L.map("map", { worldCopyJump: true, minZoom: 1, maxZoom: 7, zoomSnap: 0.5, attributionControl: true })
      .setView([30, 15], 2);
    map.attributionControl.setPrefix(false).addAttribution("Borders: Natural Earth");

    Promise.all([loadJson("data/world.geojson"), loadJson("data/countries.json"), loadJson("data/meta.json")])
      .then(function (res) {
        state.countries = res[1].countries || {};
        state.meta = res[2];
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
        var m = /country=([A-Z]{2})/.exec(location.hash);
        if (m) openCountry(m[1]);
      })
      .catch(function (err) {
        console.error(err);
        showMessage(t("load_error"));
      });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
