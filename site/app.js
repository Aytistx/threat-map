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
    map: null, layersByIso: {}, changes: [] };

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
    html += '<div class="chg-meta"><span>' + esc(formatDate(c.at)) + "</span>";
    if (c.url) html += '<button type="button" class="link-btn" data-open="' + esc(c.url) + '">' + esc(t("open_source")) + " ↗</button>";
    html += "</div></div></div>";
    return html;
  }

  function bindChangeLinks(root) {
    Array.prototype.forEach.call(root.querySelectorAll("[data-open]"), function (b) {
      b.addEventListener("click", function () { openLink(b.dataset.open); });
    });
    Array.prototype.forEach.call(root.querySelectorAll(".chg-country"), function (b) {
      b.addEventListener("click", function () { openCountry(b.dataset.iso); });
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

  function openFeed() {
    state.selected = null;
    if (state.layer) state.layer.setStyle(styleFor);
    var body = document.getElementById("sheet-body");
    var html = '<h2 class="c-name">' + esc(t("feed_title")) + "</h2>";
    html += state.changes.length
      ? state.changes.map(function (c) { return changeItem(c, true); }).join("") + '<p class="note">' + esc(t("signal_note")) + "</p>"
      : '<p class="note">' + esc(t("feed_empty")) + "</p>";
    body.innerHTML = html;
    bindChangeLinks(body);
    var sheet = document.getElementById("sheet");
    sheet.classList.add("open");
    sheet.setAttribute("aria-hidden", "false");
    state.feedOpen = true;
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
  function regionsBlock(s) {
    if (!s.regions || !s.regions.length) return "";
    var anyTr = false;
    var items = s.regions.map(function (r) {
      var tr = r.tr && r.tr[state.lang];
      if (tr) anyTr = true;
      return '<li><span class="reg-level" data-level="' + r.level + '">' + esc(t("level_" + r.level)) + "</span>"
        + '<span class="reg-text" lang="' + state.lang + '"' + (tr ? "" : " hidden") + ">" + esc(tr || "") + "</span>"
        + '<span class="reg-text" lang="' + srcLang(s.src) + '"' + (tr ? " hidden" : "") + ">" + esc(r.text) + "</span></li>";
    }).join("");
    return '<div class="src-regions"><div class="src-regions-title">' + esc(t("regions_title")) + "</div><ul>" + items + "</ul>"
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

  function renderSheet(iso) {
    var c = state.details[iso];
    var body = document.getElementById("sheet-body");
    var html = '<h2 class="c-name">' + esc(countryName(iso)) + "</h2>";
    if (!c && state.countries[iso]) {
      html += '<p class="note">' + esc(t(state.detailErrors[iso] ? "load_error" : "loading")) + "</p>";
      body.innerHTML = html;
      if (!state.detailErrors[iso]) loadDetail(iso);
      return;
    }
    if (!c) {
      html += '<p class="note">' + esc(t("no_data_country")) + "</p>" + gdacsBlock(iso) + informBlock(iso);
      body.innerHTML = html;
      bindChangeLinks(body);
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
    body.innerHTML = html;
    bindChangeLinks(body);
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

  function openLink(url) {
    // Ссылки только на страницы МИДов из данных; в Telegram — внешний браузер
    if (!/^https:\/\//.test(url)) return;
    if (tg && tg.openLink) tg.openLink(url); else window.open(url, "_blank", "noopener");
  }

  function openCountry(iso) {
    state.feedOpen = false;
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

  function openFromHash() {
    var m = /country=([A-Z]{2})/.exec(location.hash);
    if (m && m[1] !== state.selected) openCountry(m[1]);
  }

  function closeSheet() {
    state.selected = null;
    state.feedOpen = false;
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
    else if (state.feedOpen) openFeed();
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

    var changesReq = loadJson("data/changes.json").catch(function () { return { changes: [] }; });
    loadJson("data/gdacs.json").then(function (d) {
      state.gdacs = d;
      var opt = document.querySelector('#layer option[value="gdacs"]');
      opt.hidden = false; opt.disabled = false;
      syncGdacsMarkers();
      if (state.selected) renderSheet(state.selected);
    }).catch(function () { /* слоя нет */ });
    // INFORM — дополнительный слой: без него карта МИДов работает как раньше
    loadJson("data/inform.json").then(function (d) {
      state.inform = d;
      var opt = document.querySelector('#layer option[value="inform"]');
      opt.hidden = false; opt.disabled = false;
      if (state.selected) renderSheet(state.selected);
    }).catch(function () { /* слоя нет */ });
    Promise.all([loadJson("data/world.geojson"), loadJson("data/countries.json"), loadJson("data/meta.json"), changesReq])
      .then(function (res) {
        state.countries = res[1].countries || {};
        state.meta = res[2];
        state.changes = res[3].changes || [];
        var weekAgo = Date.now() - 7 * 864e5;
        var fresh = state.changes.filter(function (c) { return new Date(c.at).getTime() > weekAgo && c.strength !== "low"; }).length;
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
