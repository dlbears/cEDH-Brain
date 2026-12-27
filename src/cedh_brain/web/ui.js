"use strict";
/* The page's plumbing: DOM helpers, the JSON API client, number formatting with labels, the top bar and the router.
   Every number shown comes from an API response; nothing here computes a statistic. */
const App = (() => {
  const app = { screens: {}, filters: loadFilters(), prov: null, summary: null, flash: null, flashError: null };
  const main = () => document.getElementById("app");

  /* ---- DOM ---- */
  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === false || value === null || value === undefined) continue;
      if (key === "onclick" || key === "onchange" || key === "oninput" || key === "onsubmit") node[key] = value;
      else node.setAttribute(key, value === true ? "" : String(value));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  /* ---- API ---- */
  class ApiFail extends Error {
    constructor(status, error, detail) {
      super(detail ? `${error}: ${detail}` : error);
      this.status = status; this.error = error; this.detail = detail;
    }
  }

  async function api(method, path, body) {
    const options = { method, headers: {} };
    if (method !== "GET") {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body || {});
    }
    let response;
    try { response = await fetch(path, options); }
    catch (error) { throw new ApiFail(0, "cannot reach the local server", "is scripts/serve.py still running?"); }
    let data = null;
    try { data = await response.json(); } catch (error) { /* an empty or non-JSON body */ }
    if (!response.ok) throw new ApiFail(response.status, (data && data.error) || "request failed", (data && data.detail) || "");
    return data;
  }
  const get = path => api("GET", path);
  const post = (path, body) => api("POST", path, body);

  function filterQuery() {
    const parts = [];
    if (app.filters.since_days === null) parts.push("all_time");
    else parts.push(`since_days=${app.filters.since_days}`);
    if (app.filters.min_players) parts.push(`min_players=${app.filters.min_players}`);
    return parts.join("&");
  }

  function applyFiltersFromQuery(query) {
    if (query.has("all_time")) app.filters.since_days = null;
    else if (query.has("since_days") && Number.isInteger(Number(query.get("since_days")))) app.filters.since_days = Number(query.get("since_days"));
    if (query.has("min_players")) {
      const value = query.get("min_players");
      app.filters.min_players = !value || value === "null" ? null : Number(value);
    }
    localStorage.setItem("cedh.filters", JSON.stringify(app.filters));
  }

  function writeFiltersIntoHash() {
    const raw = location.hash.replace(/^#/, "") || "/";
    const [path, queryText = ""] = raw.split("?");
    const query = new URLSearchParams(queryText);
    query.delete("since_days"); query.delete("all_time"); query.delete("min_players");
    if (app.filters.since_days === null) query.set("all_time", "1");
    else query.set("since_days", String(app.filters.since_days));
    if (app.filters.min_players) query.set("min_players", String(app.filters.min_players));
    const next = `#${path}?${query}`;
    if (location.hash !== next) location.hash = next;
    else route();
  }
  const enc = encodeURIComponent;

  function loadFilters() {
    const fallback = { since_days: 180, min_players: null };
    try {
      const saved = JSON.parse(localStorage.getItem("cedh.filters"));
      if (saved && (saved.since_days === null || Number.isInteger(saved.since_days))) return { ...fallback, ...saved };
    } catch (error) { /* ignore a damaged value */ }
    return fallback;
  }

  /* ---- numbers with their labels ---- */
  const na = reason => h("span", { class: "na" }, `n/a (${reason})`);
  const kindTag = kind => h("span", { class: `kind kind-${kind}` }, kind);
  const pct = (v, d = 1) => `${(v * 100).toFixed(d)}%`;
  const signed = (v, d = 1) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(d)}`;
  const pts = v => `${signed(v * 100)} points`;

  /* A figure: the value, its kind (exact / counted / estimate), its sample, and its interval on hover. */
  function figure(text, kind, sample, interval) {
    const wrap = h("span", { class: "figure", title: [sample, interval].filter(Boolean).join("; ") }, h("strong", {}, text), kindTag(kind));
    if (sample) wrap.append(h("span", { class: "sample" }, sample));
    return wrap;
  }
  const interval = (low, high, fmt) => (low === null || low === undefined ? "no interval" : `likely range ${fmt(low)} to ${fmt(high)}`);

  function rateFigure(fig, sampleText) {
    if (!fig || fig.value === null) return na(fig && fig.players === 0 ? "no decks on this side" : "no games with a known record");
    return figure(pct(fig.value), "estimate", sampleText || `${fig.numerator} of ${fig.denominator}, ${fig.players} players`, interval(fig.low, fig.high, pct));
  }

  function deltaFigure(delta, sample, fallback, unit = "points") {
    if (!delta || delta.shrunk === null || delta.shrunk === undefined) return na(delta && delta.reason ? delta.reason : fallback || "not available");
    const text = unit === "points" ? pts(delta.shrunk) : signed(delta.shrunk);
    return figure(text, "estimate", sample, interval(delta.low, delta.high, v => (unit === "points" ? pts(v) : signed(v))));
  }

  function table(caption, headers, rows, className) {
    const t = h("table", { class: className });
    if (caption) t.append(h("caption", {}, caption));
    t.append(h("thead", {}, h("tr", {}, headers.map(x => h("th", { scope: "col" }, x)))));
    t.append(h("tbody", {}, rows.map(r => h("tr", {}, r.map(c => h("td", {}, c))))));
    return t;
  }

  const front = name => name.split(" // ")[0].trim().toLowerCase();
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  function localTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso || "";
    const pad = value => String(value).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }
  function dayFromUnix(seconds) {
    if (seconds === null || seconds === undefined || seconds === "") return "";
    const date = new Date(Number(seconds) * 1000);
    if (Number.isNaN(date.getTime())) return String(seconds);
    return date.toISOString().slice(0, 10);
  }
  function deckOptionLabel(deck, decks) {
    const twins = (decks || []).filter(item => item.name === deck.name).length > 1;
    return twins ? `${deck.name} (${deck.commanders}, ${deck.id})` : `${deck.name} (${deck.commanders})`;
  }

  function ageText(iso) {
    const seconds = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
    if (!isFinite(seconds)) return "unknown age";
    if (seconds < 90) return "just now";
    if (seconds < 5400) return `${Math.round(seconds / 60)} minutes ago`;
    if (seconds < 129600) return `${Math.round(seconds / 3600)} hours ago`;
    return `${Math.round(seconds / 86400)} days ago`;
  }

  function errorBox(error) {
    const lines = [h("strong", {}, error.error || "Something went wrong"), error.detail ? `: ${error.detail}` : error.message && !error.error ? error.message : ""];
    return h("div", { class: "error", role: "alert" }, lines);
  }

  /* ---- the top bar: filled from the latest analysis response ---- */
  const WINDOWS = [[30, "30 days"], [90, "90 days"], [180, "180 days"], [365, "365 days"], [null, "all time"]];
  const SIZES = [[null, "any size"], [16, "16+ players"], [30, "30+ players"], [50, "50+ players"], [100, "100+ players"], [250, "250+ players"]];

  function filterControls(style = "compact") {
    const windows = WINDOWS.some(([value]) => value === app.filters.since_days) ? WINDOWS : [...WINDOWS, [app.filters.since_days, `${app.filters.since_days} days`]].sort((a, b) => (a[0] === null) - (b[0] === null) || a[0] - b[0]);
    const windowLabel = value => (value === null ? "All Time" : { 30: "Past Month", 90: "Past 3 Months", 180: "Past 6 Months", 365: "Past Year" }[value] || `Past ${value} Days`);
    const sizeLabel = value => (value === null ? "All Events" : `${value}+ Players`);
    const idp = style === "dashboard" ? "d" : "f";
    const windowSelect = h("select", { id: `${idp}-window`, "aria-label": "Window before the newest tournament" },
      windows.map(([value, label]) => h("option", { value: String(value), selected: app.filters.since_days === value }, style === "dashboard" ? windowLabel(value) : label)));
    const sizeSelect = h("select", { id: `${idp}-size`, "aria-label": "Smallest tournament size" },
      SIZES.map(([value, label]) => h("option", { value: String(value), selected: app.filters.min_players === value }, style === "dashboard" ? sizeLabel(value) : label)));
    const changed = () => {
      app.filters = {
        since_days: windowSelect.value === "null" ? null : Number(windowSelect.value),
        min_players: sizeSelect.value === "null" ? null : Number(sizeSelect.value),
      };
      localStorage.setItem("cedh.filters", JSON.stringify(app.filters));
      writeFiltersIntoHash();
    };
    windowSelect.onchange = changed; sizeSelect.onchange = changed;
    if (style === "dashboard") return [h("span", { class: "select-inline" }, "from ", windowSelect), h("span", { class: "select-inline" }, "in ", sizeSelect)];
    return [h("label", {}, "Window ", windowSelect), h("label", {}, "Size ", sizeSelect)];
  }

  function renderBar() {
    const bar = document.getElementById("bar");
    const prov = app.prov;
    const items = [];
    if (prov) {
      const subject = prov.subject || {};
      const commander = (prov.deck && prov.deck.commander) || subject.commander || (subject.commanders || []).join("; ") || (subject.decks || []).join(" vs ") || subject.deck;
      if (commander) items.push(h("span", { class: "item", id: "bar-commander" }, h("b", {}, "Commander "), commander));
      if (prov.deck && prov.deck.name) {
        items.push(h("span", { class: "item", id: "bar-deck" }, h("b", {}, "Deck "), `${prov.deck.name} version ${prov.deck.version}`,
          prov.deck.legal === false ? " (not legal as built)" : ""));
      } else if (prov.deck && prov.deck.kind === "preview") {
        items.push(h("span", { class: "item", id: "bar-deck" }, h("b", {}, "Deck "), "unsaved preview (read-only)"));
      }
      const w = prov.window || {};
      const credit = (prov.credits && prov.credits[0]) || prov.snapshot.credit || "tournament data";
      const creditText = String(credit).startsWith("Data provided by") ? credit : `Data provided by ${credit}`;
      items.push(h("span", { class: "item", id: "bar-data" },
        `${creditText} · ${plural(prov.snapshot.tournaments, "tournament")}, last event ${prov.snapshot.span.end || "n/a (undated)"}, import time ${prov.snapshot.import_time || "n/a (import time unknown)"}${prov.snapshot.file && prov.snapshot.file !== "tournaments.duckdb" ? " · sample data" : ""}`));
      items.push(h("span", { class: "item", id: "bar-window" }, h("b", {}, "Window "),
        w.start ? `${w.start} to ${w.end}, ${plural(w.tournaments, "tournament")}` : "no tournaments in the window",
        prov.filters.all_time ? " (all time)" : ` (last ${prov.filters.since_days} days)`,
        prov.filters.min_players ? `, ${prov.filters.min_players}+ players` : ""));
      for (const field of prov.fields || []) {
        items.push(h("span", { class: "item" }, h("b", {}, "Field "), `${field.commander}: `,
          field.decks === null ? na("no field") : `${plural(field.decks, "deck")} (counted)`));
      }
    } else if (app.summary) {
      const s = app.summary;
      const credit = s.credit || "tournament data";
      const creditText = String(credit).startsWith("Data provided by") ? credit : `Data provided by ${credit}`;
      items.push(h("span", { class: "item", id: "bar-data" },
        s.span ? `${creditText} · ${plural(s.tournaments, "tournament")}, ${new Date(s.span[0] * 1000).toISOString().slice(0, 10)} to ${new Date(s.span[1] * 1000).toISOString().slice(0, 10)}${s.sample ? " · sample data" : ""}` : "no tournaments saved yet"));
    }
    items.push(...filterControls());
    if (prov && prov.small_sample) items.push(h("span", { class: "warn", id: "bar-small" }, "Small sample: a field under 30 decks, so read every figure as a rough estimate."));
    for (const problem of (prov && prov.problems) || []) items.push(h("span", { class: "problem" }, `Could not get ${problem.part}: ${problem.detail}`));
    bar.replaceChildren(...items);
  }

  function setProvenance(prov) { app.prov = prov; renderBar(); }

  /* ---- router: #/screen/arg?query ---- */
  let routeToken = 0;

  function parseHash() {
    const raw = location.hash.replace(/^#/, "") || "/";
    const [path, query = ""] = raw.split("?");
    return { parts: path.split("/").filter(Boolean).map(decodeURIComponent), query: new URLSearchParams(query) };
  }

  async function route() {
    const token = ++routeToken;
    const { parts, query } = parseHash();
    if (query.has("since_days") || query.has("all_time") || query.has("min_players")) applyFiltersFromQuery(query);
    const rawName = parts[0] || "load";
    const name = rawName === "threats" ? "threat" : rawName;
    const screen = app.screens[name] || app.screens.missing;
    const deckScreens = new Set(["load", "preview", "deck", "edit", "suggestions"]);
    document.querySelectorAll("#nav a").forEach(a => {
      const active = a.dataset.screen === name || (a.dataset.screen === "load" && deckScreens.has(name));
      if (active) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    closePanel();
    const root = main();
    root.replaceChildren(h("p", { class: "muted" }, "Loading…"));
    app.prov = null;
    renderBar();
    try {
      const view = await screen(parts.slice(1), query, () => token === routeToken);
      if (token !== routeToken) return;
      root.replaceChildren(...(app.flash ? [h("div", { class: "ok", role: "status" }, app.flash)] : []), ...(app.flashError ? [errorBox(app.flashError)] : []), view);
      app.flash = null; app.flashError = null;
      root.focus({ preventScroll: true });
    } catch (error) {
      if (token !== routeToken) return;
      root.replaceChildren(errorBox(error), h("p", {}, h("a", { href: "#/" }, "Back to the decks")));
    }
  }

  /* ---- the card panel ---- */
  let panelOpener = null;
  function closePanel() {
    const panel = document.getElementById("panel");
    panel.hidden = true; panel.replaceChildren();
    if (panelOpener && document.contains(panelOpener)) panelOpener.focus();
    panelOpener = null;
  }
  function openPanel(opener, ...children) {
    const panel = document.getElementById("panel");
    panelOpener = opener || panelOpener;
    panel.replaceChildren(h("button", { type: "button", id: "panel-close", onclick: closePanel }, "Close"), ...children);
    panel.hidden = false;
    const heading = panel.querySelector("h2");
    if (heading) { heading.tabIndex = -1; heading.focus(); }
  }
  document.addEventListener("keydown", event => { if (event.key === "Escape" && !document.getElementById("panel").hidden) closePanel(); });

  /* ---- theme: system preference by default, the toggle's choice remembered ---- */
  const THEME_KEY = "cedh-theme";
  const systemTheme = () => (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  const currentTheme = () => document.documentElement.dataset.theme || systemTheme();

  function applyTheme(theme) {
    if (theme === systemTheme()) delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = theme;
    const button = document.getElementById("theme-toggle");
    if (button) {
      const next = theme === "dark" ? "day" : "night";
      button.textContent = theme === "dark" ? "☀ Day" : "☾ Night";
      button.setAttribute("aria-label", `Switch to ${next} mode (currently ${theme} mode)`);
    }
  }

  function toggleTheme() {
    const next = currentTheme() === "dark" ? "light" : "dark";
    try { localStorage.setItem(THEME_KEY, next); } catch (error) { /* the choice lasts this visit only */ }
    applyTheme(next);
  }

  function initTheme() {
    applyTheme(currentTheme());
    document.getElementById("theme-toggle").onclick = toggleTheme;
    matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (!localStorage.getItem(THEME_KEY)) applyTheme(currentTheme());
    });
  }

  /* ---- keyboard shortcuts: 1-8 switch screens, ? lists them ---- */
  const SHORTCUTS = [
    ["1", "Decks"], ["2", "Meta"], ["3", "Package"], ["4", "Threats"], ["5", "Compare"], ["6", "Draft"], ["7", "Replay"], ["8", "Pulse"], ["?", "This list"],
  ];

  function shortcutsDialog() {
    const dialog = h("dialog", { id: "shortcuts", "aria-label": "Keyboard shortcuts" },
      h("h2", {}, "Keyboard shortcuts"),
      h("ul", { class: "plain" }, SHORTCUTS.map(([key, label]) => h("li", {}, h("kbd", {}, key), ` ${label}`))),
      h("form", { method: "dialog" }, h("button", { class: "btn" }, "Close")));
    document.body.append(dialog);
    dialog.showModal();
  }

  const SCREEN_KEYS = { "1": "load", "2": "meta", "3": "package", "4": "threat", "5": "compare", "6": "draft", "7": "replay", "8": "pulse" };
  document.addEventListener("keydown", event => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    const target = event.target;
    if (target && (target.closest("input, textarea, select") || target.isContentEditable)) return;
    const screen = SCREEN_KEYS[event.key];
    if (screen) { location.hash = `#/${screen === "load" ? "" : screen}`; event.preventDefault(); }
    else if (event.key === "?" && !document.getElementById("shortcuts")) { shortcutsDialog(); event.preventDefault(); }
  });

  /* ---- pagination: slices of a long list, with a « ‹ n/m › » nav ---- */
  function pagerNav(page, pages, go, label) {
    if (pages <= 1) return "";
    const button = (text, target, disabled, title) => h("button", { type: "button", class: "btn small",
      disabled: disabled ? "" : null, "aria-label": title, onclick: () => target !== null && go(target) }, text);
    return h("nav", { class: "pager", "aria-label": label || "Pages" },
      button("«", 0, page === 0, "First page"), button("‹", page - 1, page === 0, "Previous page"),
      h("span", { class: "pager-state" }, `page ${page + 1} of ${pages}`),
      button("›", page + 1, page >= pages - 1, "Next page"), button("»", pages - 1, page >= pages - 1, "Last page"));
  }

  function sectionLinks(items) {
    return h("nav", { class: "tabs", "aria-label": "Sections of this screen" }, items.map(([id, label]) => h("a", { href: `#sec-${id}`, onclick: e => { e.preventDefault(); const t = document.getElementById(`sec-${id}`); if (t) { t.scrollIntoView(); t.focus({ preventScroll: true }); } } }, label)));
  }

  async function boot() {
    initTheme();
    try {
      const config = await get("/api/config");
      if (localStorage.getItem("cedh.filters") === null) app.filters = { ...app.filters, since_days: config.default_window_days };
    } catch (error) { /* the built-in default stays */ }
    try { app.summary = await get(`/api/summary?${filterQuery()}`); } catch (error) { /* the bar shows what it can */ }
    try {
      const credits = document.getElementById("credits");
      if (credits && app.summary && app.summary.credit) {
        credits.replaceChildren(h("p", {}, `${app.summary.credit}. Card data from Scryfall. Combos from Commander Spellbook. Everything on this page is computed on this computer; "associated with" never means "caused by".`));
      }
    } catch (error) { /* the built-in footer stays */ }
    window.addEventListener("hashchange", route);
    route();
  }

  const deltaClass = v => (v > 0 ? "delta-up" : v < 0 ? "delta-down" : "delta-flat");

Object.assign(app, { h, get, post, api, ApiFail, filterQuery, enc, na, kindTag, pct, pts, signed, figure, deltaClass, filterControls, pagerNav, interval, rateFigure, deltaFigure, table, front, plural, localTime, dayFromUnix, deckOptionLabel, ageText, errorBox, setProvenance, renderBar, route, openPanel, closePanel, sectionLinks, boot, main, applyTheme, currentTheme, toggleTheme });
  return app;
})();
