"use strict";
/* Screens 1 and 2: load a deck, and read one deck against its field. Clicking a card opens its detail panel. */
(() => {
  const { h, get, post, enc, na, pct, pts, figure, interval, rateFigure, deltaFigure, table, front, plural, errorBox } = App;

  const IMPORT_HINT = "What to try: a public or unlisted Moxfield or Archidekt deck link, an EDHTop16 decklist link, or the list pasted as text with one card per line, such as `1 Sol Ring`, and the commander under a `// Commander` line.";
  const TYPE_ORDER = ["Creature", "Planeswalker", "Artifact", "Enchantment", "Instant", "Sorcery", "Battle", "Land"];
  /* Why a rating row has no figure: the library's own first reason, else the plain absence of games. */
  const why = row => (row.reasons && row.reasons.length ? row.reasons[0] : "no games with a known record");
  const GROUP_NOTE = "Rating words and differences are associated with the field's results, never a cause.";

  function fractionFigure(rate, empty) {
    if (!rate || rate.value === null || rate.value === undefined) return na(empty);
    return figure(pct(rate.value), "counted", `${rate.numerator} of ${rate.denominator}`);
  }

  function sliceTable(slices) {
    if (!slices || slices.reason) return h("p", {}, na((slices && slices.reason) || "no dated deck of this commander"));
    return h("div", { class: "tablewrap" }, table("30-day trend bins counted back from the newest dated field deck, not from the window anchor. Counts are counted. Rates are plain ratios, with no interval.", ["From", "To", "Decks", "Win rate", "Draw rate", "Meta share"],
      slices.slices.map(s => [
        s.from, s.to, figure(String(s.decks), "counted", `${s.games} games`),
        fractionFigure(s.win_rate, "no games in this slice"),
        fractionFigure(s.draw_rate, "no games in this slice"),
        fractionFigure(s.meta_share, "no entries naming a commander"),
      ])));
  }

  function gapNote(gap) {
    if (!gap) return h("p", { class: "muted", id: "dash-gap" }, "Selection gap: n/a (no covered entries in a tournament with a known cut).");
    return h("p", { class: "muted", id: "dash-gap" },
      `Selection gap (estimate, a warning about missing lists, not a correction): covered conversion ${gap["covered conversion"]}%, all entries ${gap["all entries conversion"]}% (${gap["covered entries"]} covered of ${gap["all entries"]} entries with a known cut).`);
  }

  function coverageFigure(cov) {
    if (!cov) return na("no window");
    const cuts = `${cov.positive_cut_tournaments ?? cov.known_cut_tournaments} positive cuts, ${cov.zero_cut_tournaments ?? "n/a"} verified zero, ${cov.unknown_cut_tournaments ?? "n/a"} unknown`;
    const text = `${cov.tournaments} tournaments, ${cov.entries} entries, ${cov.commander_entries} naming this commander (participation), ${cov.complete_decks} complete decks (list analysis), ${cuts}`;
    return figure(text, "exact", "a Swiss standing is not a top cut");
  }

function pips(colors) {
  return colors.map(color => h("span", { class: `pip pip-${color}`, title: color === "C" ? "colourless" : color }, color));
}

function cardImage(c) {
  const box = h("figure", { class: "art-slot", style: "margin:0" });
  if (c.image_uri) {
  const img = h("img", { src: c.image_uri, alt: `${c.name} card image`, width: "210", height: "293", loading: "lazy" });
  img.onerror = () => { img.replaceWith(imagePlaceholder(c)); };
  box.append(img);
  } else box.append(imagePlaceholder(c));
  return box;
}

function imagePlaceholder(c) {
  return h("div", { class: "placeholder", "data-placeholder": "true", role: "img",
    "aria-label": `${c.name}, colour identity ${((c.color_identity || []).join(" ")) || "colourless"}` },
  h("strong", {}, c.name),
  h("div", { class: "pips" }, ...pips(c.color_identity || [])),
  c.scryfall_uri ? h("a", { href: c.scryfall_uri, target: "_blank", rel: "noopener" }, "View on Scryfall") : h("span", {}, "no image available"));
}


  /* ------------------------------------------------------------ screen 1: load */

  App.screens.load = async () => {
    const listing = await get("/api/decks");
    const message = h("div", { id: "load-message" });
    const source = h("textarea", { id: "source", name: "source", rows: 8, "aria-describedby": "load-help", spellcheck: "false" });
    const form = h("form", { id: "load-form" },
      h("label", { for: "source" }, "A deck link, or the deck list pasted as text"), source,
      h("p", { id: "load-help", class: "muted" }, IMPORT_HINT),
      h("div", { class: "row" }, h("button", { type: "submit", class: "primary" }, "Show statistics")));
    form.onsubmit = async event => {
      event.preventDefault();
      message.replaceChildren();
      try {
        const preview = await post("/api/decks/preview", { source: source.value });
        sessionStorage.setItem(`cedh.preview.${preview.token}`, JSON.stringify(preview));
        location.hash = `#/preview/${preview.token}`;
      } catch (error) {
        message.replaceChildren(errorBox(error), h("p", { class: "muted" }, error.status === 422 || error.status === 400 ? IMPORT_HINT : ""));
      }
    };
    return h("div", { class: "load-screen" },
      h("header", { class: "page-head" },
        h("h1", { class: "page-title" }, "Load a deck"),
        h("p", { class: "page-sub" }, "Paste a Moxfield, Archidekt or EDHTop16 link, or the deck list as text — or open one of your saved decks.")),
      h("div", { class: "cols" },
        h("section", { class: "card", id: "load-card" }, form, message),
        h("section", { class: "card", id: "saved" }, savedDecks(listing))),
      lookup());
  };

  function savedDecks(listing) {
    const out = h("div", { class: "saved-list" }, h("h2", {}, "Your saved decks"));
    if (!listing.decks.length) {
      out.append(h("p", { class: "muted" }, "No saved decks yet. Show the statistics of a deck above, then choose “Save as my deck”."));
    } else {
      out.append(App.table("", ["Deck", "Commander", "Latest version", "Updated", ""], listing.decks.map(d => [
        h("a", { href: `#/deck/${enc(d.id)}` }, d.name), d.commanders, d.latest_version === null ? na("no readable version") : `version ${d.latest_version}`,
        d.updated_at ? d.updated_at.slice(0, 16).replace("T", " ") : na("unknown"),
        h("span", {}, h("a", { href: `#/edit/${enc(d.id)}` }, "Edit"), " · ", h("a", { href: `#/suggestions/${enc(d.id)}` }, "Suggestions"),
          d.damaged.length ? h("span", { class: "note" }, ` skipped damaged files: ${d.damaged.join(", ")}`) : ""),
      ])));
    }
    for (const entry of listing.damaged) out.append(h("p", { class: "note" }, entry));
    return out;
  }

  /* The plan 2 lookup: one commander's entries and most played cards in the whole snapshot. */
  function lookup() {
    const result = h("div", { id: "lookup-result" });
    const name = h("input", { id: "commander", type: "text", placeholder: "Commander name" });
    const form = h("form", {}, h("div", { class: "row" }, h("label", {}, "Commander name", name), h("button", { type: "submit" }, "Show")));
    form.onsubmit = async event => {
      event.preventDefault();
      try {
        const d = await get(`/api/commander?name=${enc(name.value)}&${App.filterQuery()}`);
        result.replaceChildren();
        if (d === null) { result.append(h("p", {}, "No entries for that commander.")); return; }
        const sample = n => `sample ${n}`;
        result.append(h("h3", {}, d.commander));
        if (!d.reliable) result.append(h("p", { class: "note" }, `not enough data: ${d.entries} entries (30 needed), so treat these numbers as a small sample.`));
        result.append(table(null, ["Figure", "Value"], [
          ["Entries", figure(String(d.entries), "exact", sample(d.entries))],
          ["Window coverage", coverageFigure(d.coverage)],
          ["Win rate", d["win rate"] === null ? na("no games") : figure(`${d["win rate"]}%`, "counted", `${d.games} games`)],
          ["Draw rate", d["draw rate"] === null ? na("no games") : figure(`${d["draw rate"]}%`, "counted", `${d.games} games`)],
          ["Top cuts", figure(String(d["top cuts"]), "exact", `${d["known cuts"]} entries in tournaments with a known top cut`)],
          ["Conversion rate", d["conversion rate"] === null ? na("no tournaments with a known top cut; a Swiss standing is not a top cut") : figure(`${d["conversion rate"]}%`, "estimate", `${d["known cuts"]} entries with a known cut`)],
          ["Meta share", d["meta share"] === null ? na("no decks") : figure(`${d["meta share"]}%`, "counted", `${d["all entries"]} entries with a deck`)],
        ]));
        result.append(sliceTable(d.slices));
        result.append(table(`Most played cards across ${d["complete decks"]} complete decks`, ["Card", "Decks running it"],
          d.cards.map(c => [c.name, figure(`${c.with} of ${c.of}`, "exact", `sample ${c.of}`)])));
      } catch (error) { result.replaceChildren(h("p", {}, "could not load data")); }
    };
    return h("details", { class: "block" }, h("summary", {}, "Look up a commander with the current window and size filters"), form, result);
  }

  /* ------------------------------------------------------------ screen 2: one deck */

  function previewFrom(token) {
    try { return JSON.parse(sessionStorage.getItem(`cedh.preview.${token}`)); } catch (error) { return null; }
  }

  function draftKey(id, base) { return `cedh.draft.${id}.${base}`; }

  App.screens.deck = async (args, query, current) => deckScreen(args, query, current, false);
  App.screens.preview = async (args, query, current) => deckScreen(["preview", ...args], query, current, true);

  async function deckScreen(args, query, current) {
    const isPreview = args[0] === "preview";
    const token = isPreview ? args[1] : null;
    let id = null, deck, version = null, warnings, legal, unavailable = null, latest = null, name = null;
    if (isPreview) {
      const stored = previewFrom(token);
      if (!stored) throw { error: "This preview is no longer here", detail: "Load the deck again from the Decks screen." };
      deck = stored.deck; warnings = stored.warnings; legal = stored.legal; unavailable = stored.warnings_unavailable; name = stored.name;
    } else {
      id = args[0];
      const wanted = query.get("version");
      const detail = await get(`/api/decks/${enc(id)}${wanted ? `?version=${enc(wanted)}` : ""}`);
      deck = detail.version.deck; version = detail.version.number; warnings = detail.warnings; legal = detail.legal; unavailable = detail.warnings_unavailable; name = detail.deck.name;
      latest = wanted ? (await get(`/api/decks/${enc(id)}/versions`)).versions.slice(-1)[0].number : version;
    }
    const ref = isPreview ? `preview:${token}` : id;
    const refQuery = `deck=${enc(ref)}${!isPreview && query.get("version") ? `&version=${enc(query.get("version"))}` : ""}&${App.filterQuery()}`;
    const readOnly = isPreview || (latest !== null && version !== latest);
    const draft = !isPreview && !readOnly && localStorage.getItem(draftKey(id, version));

    const data = { deck, ratings: null, stats: null, combosFallback: null, summary: null };
    const cardGroupsShown = new Set();
    const comboPages = {};
    const thumbCache = new Map();
    const root = h("div", { class: "deck-screen" });
    const dash = dashboard();
    root.append(actions(), dash, App.sectionLinks([["cards", "Cards"], ["bestlists", "Reference lists"], ["legality", "Legality"], ["ratings", "Ratings"], ["insights", "Insights"], ["combos", "Combos"], ["composition", "Composition"], ["mana", "Mana and hands"], ["associations", "Associations"]]));
    const sections = {};
    for (const [key, title] of [["cards", "Cards"], ["bestlists", "Reference lists"], ["legality", "Legality"], ["ratings", "Card ratings"], ["insights", "Insights"], ["combos", "Known combos"], ["composition", "Composition against the field"], ["mana", "Mana and opening hands"], ["associations", "Associations"]]) {
      sections[key] = h("section", { class: "block", id: `sec-${key}`, tabindex: "-1" }, h("h2", {}, title), h("p", { class: "muted" }, "Loading…"));
      root.append(sections[key]);
    }
    const fill = (key, ...nodes) => { if (current()) sections[key].replaceChildren(h("h2", {}, sections[key].querySelector("h2").textContent), ...nodes); };
    const fail = (keys, error) => keys.forEach(key => fill(key, errorBox(error)));

    renderLegality();
    renderCards();
    get(`/api/analysis/summary?${refQuery}`).then(summary => {
      data.summary = summary;
      if (current()) { renderDashboard(); renderBestLists(); }
    }).catch(error => fail(["bestlists"], error));
    get(`/api/analysis/ratings?${refQuery}`).then(ratings => {
      data.ratings = ratings;
      if (current()) App.setProvenance(ratings.provenance);
      renderCards(); renderRatings(); renderInsights(); renderComposition(); renderAssociations(); renderCombos();
      if (current()) renderDashboard();
    }).catch(error => fail(["ratings", "insights", "composition", "associations", "combos"], error));
    get(`/api/analysis/stats?${refQuery}`).then(stats => {
      data.stats = stats;
      renderCards(); renderMana();
    }).catch(error => fail(["mana"], error));
    return root;

    /* ---- the summary dashboard beside the commander's card image ---- */
    function dashboard() {
      const box = h("section", { class: "card dashboard", id: "dashboard" },
        h("div", { class: "art", id: "dash-art" }, h("p", { class: "loading-line" }, h("span", { class: "spinner", "aria-hidden": "true" }), "Loading the commander…")),
        h("div", { class: "dash-main" },
          h("div", { class: "commander-line", id: "dash-commander-line" }, ""),
          h("h1", { id: "dash-title" }, name || "Deck",
            isPreview ? h("span", { class: "readonly", id: "readonly-mark" }, "read-only preview")
              : readOnly ? h("span", { class: "readonly", id: "readonly-mark" }, `read-only: version ${version} of ${latest}`)
                : h("span", { class: "badge" }, `version ${version}`),
            draft ? h("span", { class: "unsaved", id: "unsaved-mark" }, " unsaved changes") : ""),
          h("p", { class: "cmd-note" }, "DECKLIST STATS"),
          h("div", { class: "stat-rows", id: "dash-decklist" }, h("div", { class: "stat-row" },
            placeholderCell("Deck Rating"), placeholderCell("Win Rate Δ"), placeholderCell("Conv. Δ"), placeholderCell("Cards Analyzed"))),
          h("p", { class: "cmd-note" }, "COMMANDER STATS"),
          h("div", { class: "stat-rows", id: "dash-commander" }, h("div", { class: "stat-row" },
            placeholderCell("Meta Share"), placeholderCell("Cmdr Win Rate"), placeholderCell("Draw Rate"), placeholderCell("Conv. Score"), placeholderCell("Total Games"))),
          h("p", { id: "dash-coverage", class: "muted" }, ""),
          h("div", { id: "dash-slices" }),
          h("p", { class: "stat-legend", id: "dash-filters" }, "Showing data ", ...App.filterControls("dashboard"))));
      return box;
    }

    function placeholderCell(label) {
      return h("div", { class: "stat cell" }, h("div", { class: "label" }, label), h("div", { class: "value skeleton", "aria-hidden": "true" }, " "));
    }

    function renderDashboard() {
      const box = document.getElementById("dashboard");
      if (!box || !current()) return;
      const s = data.summary;
      if (s && !box.dataset.art) {
        box.dataset.art = "1";
        const art = box.querySelector("#dash-art");
        const cards = s.commander_cards || [];
        art.replaceChildren(...(cards.length ? cards.map(cardImage) : [h("p", { class: "empty" }, "No commander known.")]));
        const line = box.querySelector("#dash-commander-line");
        const pairLabel = cards.length > 1 ? h("span", { class: "badge" }, "A / B") : "";
        line.replaceChildren(...cards.flatMap(c => [h("span", { class: "pips" }, ...pips(c.color_identity || [])), h("span", {}, c.name)]), pairLabel);
      }
      const deckRow = box.querySelector("#dash-decklist .stat-row");
      const cmdRow = box.querySelector("#dash-commander .stat-row");
      if (s) {
        const d = s.deck || {};
        deckRow.replaceChildren(
          deckRatingCell(),
          deltaCell("Win Rate Δ", d.win_rate && d.win_rate.difference, "matching vs rest", v => App.pts(v), d.matching_decks),
          deltaCell("Conv. Δ", d.conversion_score && d.conversion_score.difference, "matching vs rest", v => App.signed(v), d.matching_decks),
          cardsAnalyzedCell());
        const c = s.commander;
        cmdRow.replaceChildren(
          metaShareCell(c), commanderWinCell(c), commanderDrawCell(c), conversionCell(c), gamesCell(c));
        box.querySelector("#dash-coverage").replaceChildren(coverageFigure(c.coverage), gapNote(s.selection_gap), matchNote(d));
        box.querySelector("#dash-slices").replaceChildren(sliceTable(c.slices));
      } else {
        deckRow.querySelector(".cell").replaceWith(deckRatingCell());
      }
    }

    function deckRatingCell() {
      const r = data.ratings && data.ratings.deck_rating;
      if (!r) return placeholderCell("Deck Rating");
      const value = r.rating === null ? App.na(r.reason) : h("span", { class: r.rating === "Strong" ? "good" : r.rating === "Sub-optimal" ? "badv" : "" }, r.rating);
      const shares = r.shares;
      const shareText = shares && shares.Strong !== null
        ? `from ${r.rated} rated cards: ${(shares.Strong * 100).toFixed(0)}% Strong · ${(shares.Average * 100).toFixed(0)}% Average · ${(shares["Sub-optimal"] * 100).toFixed(0)}% Sub-optimal`
        : `0 of ${r.rated_of} cards rated`;
      return h("div", { class: "stat cell", title: r.rule },
        h("div", { class: "label" }, "Deck Rating"),
        h("div", { class: "value" }, value, h("span", { class: "kind kind-counted" }, "counted")),
        h("div", { class: "sub" }, shareText, " — derived from the per-card ratings, not a composite score"));
    }

    function matchNote(d) {
      const matching = d && d.matching_decks;
      const field = d && d.field_decks;
      const rule = "A match means a field deck holds every tracked nonbasic main-deck name. That count is not a predicted result for this exact list.";
      if (matching === 0) {
        const basics = new Set(["Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"]);
        const names = [];
        for (const entry of deck.cards) {
          const name = entry.name.split(" // ")[0].trim();
          if (!basics.has(name) && !names.includes(name)) names.push(name);
          if (names.length === 2) break;
        }
        const q = new URLSearchParams();
        const commander = (deck.commanders[0] && deck.commanders[0].name) || "";
        if (commander) q.set("commander", commander);
        names.forEach(name => q.append("include", name));
        return h("p", { class: "note", id: "dash-match" },
          `${rule} No field deck matched (${matching} of ${field}). `,
          h("a", { href: `#/package?${q}` }, "Analyse a smaller package"),
          " rather than reading this as zero performance.");
      }
      if (matching === null || matching === undefined) return h("p", { class: "muted", id: "dash-match" }, rule);
      return h("p", { class: "muted", id: "dash-match" }, `${rule} ${matching} of ${field} field decks matched (counted).`);
    }

    function deltaCell(label, difference, sub, fmt, matching) {
      if (!difference) return h("div", { class: "stat cell" }, h("div", { class: "label" }, label), h("div", { class: "value" }, App.na("the package analysis did not return a difference")));
      if (difference.value === null || difference.value === undefined)
        return h("div", { class: "stat cell" }, h("div", { class: "label" }, label),
          h("div", { class: "value na" }, "n/a"), h("div", { class: "sub" }, difference.reason || "not available"));
      const cls = App.deltaClass(difference.value);
      const glyph = difference.value > 0 ? "▲ " : difference.value < 0 ? "▼ " : "± ";
      const sample = matching !== undefined && matching !== null ? `${matching} matching decks` : "";
      return h("div", { class: "stat cell", title: App.interval(difference.low, difference.high, fmt) },
        h("div", { class: "label" }, label),
        h("div", { class: `value ${cls}` }, `${glyph}${fmt(difference.value)}`, h("span", { class: "kind kind-estimate" }, "estimate")),
        h("div", { class: "sub" }, `${sub}${sample ? ` · ${sample}` : ""}`));
    }

    function cardsAnalyzedCell() {
      const ca = data.ratings && data.ratings.cards_analysed;
      if (!ca) return placeholderCell("Cards Analyzed");
      return h("div", { class: "stat cell" },
        h("div", { class: "label" }, "Cards Analyzed"),
        h("div", { class: "value" }, String(ca.analysed), h("span", { class: "kind kind-counted" }, "counted")),
        h("div", { class: "sub" }, `of ${ca.total} deck cards (nonland, commander excluded)`));
    }

    function metaShareCell(c) {
      const share = c.meta_share || {};
      return h("div", { class: "stat cell" },
        h("div", { class: "label" }, "Meta Share"),
        h("div", { class: "value" }, share.share === null || share.share === undefined ? App.na(share.reason || "no decks") : `${(share.share * 100).toFixed(1)}%`, h("span", { class: "kind kind-counted" }, "counted")),
        h("div", { class: "sub" }, share.share === null || share.share === undefined ? "" : `of all decks: ${share.matching} of ${share.submitted} with a submitted list`));
    }

    function commanderRateCell(label, rate, games) {
      const missing = !rate || rate.value === null || rate.value === undefined;
      const range = !rate || rate.low === null || rate.low === undefined
        ? "likely range n/a (fewer than two players)"
        : `likely ${pct(rate.low)} to ${pct(rate.high)} (estimate)`;
      return h("div", { class: "stat cell", title: interval(rate && rate.low, rate && rate.high, pct) },
        h("div", { class: "label" }, label),
        h("div", { class: "value" }, missing ? na("no games") : pct(rate.value), missing ? "" : h("span", { class: "kind kind-counted" }, "counted")),
        h("div", { class: "sub" }, missing ? "" : `${games} games · ${range}`));
    }

    function commanderWinCell(c) {
      return commanderRateCell("Cmdr Win Rate", c.win, c.games);
    }

    function commanderDrawCell(c) {
      return commanderRateCell("Draw Rate", c.draw, c.games);
    }

    function conversionCell(c) {
      const conv = c.conversion || {};
      return h("div", { class: "stat cell", title: App.interval(conv.low, conv.high, v => v.toFixed(0)) },
        h("div", { class: "label" }, "Conv. Score"),
        h("div", { class: "value" }, conv.value === null || conv.value === undefined ? App.na("no entries with a known top cut") : conv.value.toFixed(0), h("span", { class: "kind kind-estimate" }, "estimate")),
        h("div", { class: "sub" }, conv.value === null || conv.value === undefined ? "a Swiss standing is not a top cut" : "top cut performance · 100 = as many cuts as expected"));
    }

    function gamesCell(c) {
      return h("div", { class: "stat cell" },
        h("div", { class: "label" }, "Total Games"),
        h("div", { class: "value" }, String(c.games), h("span", { class: "kind kind-counted" }, "counted")),
        h("div", { class: "sub" }, "recorded matches"));
    }

    /* ---- the actions row under the dashboard ---- */
    function actions() {
      const actions = h("p", { class: "row" });
      if (isPreview) {
        const saveName = h("input", { type: "text", id: "save-name", value: name || "My deck", "aria-label": "Name for the saved deck" });
        const saveForm = h("form", { id: "save-form", class: "row" }, saveName, h("button", { type: "submit", class: "primary" }, "Save as my deck"));
        saveForm.onsubmit = async event => {
          event.preventDefault();
          try {
            const saved = await post("/api/decks", { copy_of: { token }, name: saveName.value });
            App.flash = `Saved as ${saved.deck_id}, version 1.`;
            location.hash = `#/deck/${enc(saved.deck_id)}`;
          } catch (error) { saveForm.after(errorBox(error)); }
        };
        actions.append(saveForm);
      } else if (!readOnly) {
        actions.append(h("a", { href: `#/edit/${enc(id)}`, id: "edit-link" }, "Edit this deck"), " · ", h("a", { href: `#/suggestions/${enc(id)}` }, "Suggestions"),
          " · ", h("a", { href: `#/package?deck=${enc(id)}` }, "Package analysis"), " · ", h("a", { href: `#/compare?first=${enc(id)}` }, "Compare"));
        actions.append(renameForm());
      } else {
        actions.append(h("a", { href: `#/deck/${enc(id)}` }, "Back to the latest version"), " · ", h("a", { href: `#/edit/${enc(id)}` }, "Versions and edit"));
      }
      return h("div", { class: "deck-actions" }, actions,
        draft ? h("p", { class: "note" }, "You have unsaved edits to this deck. ", h("a", { href: `#/edit/${enc(id)}` }, "Continue editing")) : "");
    }

    function renameForm() {
      const input = h("input", { type: "text", id: "rename", value: name, "aria-label": "Deck name" });
      const form = h("form", { class: "row" }, input, h("button", { type: "submit" }, "Rename"));
      form.onsubmit = async event => {
        event.preventDefault();
        try { await post(`/api/decks/${enc(id)}/rename`, { name: input.value }); App.route(); } catch (error) { form.after(errorBox(error)); }
      };
      const confirm = h("input", { type: "text", id: "confirm-delete", placeholder: "type the deck id to delete", "aria-label": "Type the deck id to delete it" });
      const del = h("form", { class: "row" }, confirm, h("button", { type: "submit", class: "danger" }, "Delete this deck and its history"));
      del.onsubmit = async event => {
        event.preventDefault();
        try {
          await post(`/api/decks/${enc(id)}/delete`, { confirm_id: confirm.value });
          App.flash = `Deleted ${id}.`; location.hash = "#/";
        } catch (error) { del.after(errorBox(error)); }
      };
      return h("details", {}, h("summary", {}, "Rename or delete"), form, del);
    }

    /* ---- cards ---- */
    function typeOf(cardName) {
      const info = data.stats && data.stats.cards.find(c => front(c.name) === front(cardName));
      if (!info || !info.found) return null;
      const words = info.type_line.split(" // ")[0].split("—")[0].split(" ");
      return TYPE_ORDER.find(t => words.includes(t)) || "Other";
    }

    function renderCards() {
      const mode = sections.cards.dataset.group || "type";
      const rows = new Map((data.ratings ? data.ratings.ratings : []).map(r => [front(r.name), r]));
      const groups = new Map();
      const add = (group, entry) => { if (!groups.has(group)) groups.set(group, []); groups.get(group).push(entry); };
      deck.commanders.forEach(e => add("Commander", e));
      for (const entry of deck.cards) {
        const group = mode === "board" ? "Main deck" : (data.stats ? typeOf(entry.name) || "Unknown type (card data unavailable)" : "Main deck");
        add(group, entry);
      }
      for (const [board, entries] of Object.entries(deck.extra_boards || {})) entries.forEach(e => add(board, e));
      const order = ["Commander", ...TYPE_ORDER, "Main deck", "Other", "Unknown type (card data unavailable)"];
      const names = [...groups.keys()].sort((a, b) => (order.indexOf(a) === -1 ? 99 : order.indexOf(a)) - (order.indexOf(b) === -1 ? 99 : order.indexOf(b)) || a.localeCompare(b));
      const toggle = h("p", {}, "Group by ",
        h("button", { type: "button", id: "group-type", "aria-pressed": String(mode === "type"), onclick: () => { sections.cards.dataset.group = "type"; renderCards(); } }, "type"), " ",
        h("button", { type: "button", id: "group-board", "aria-pressed": String(mode === "board"), onclick: () => { sections.cards.dataset.group = "board"; renderCards(); } }, "board"));
      const total = deck.commanders.reduce((n, e) => n + e.quantity, 0) + deck.cards.reduce((n, e) => n + e.quantity, 0);
      const body = [h("p", { class: "muted" }, `${plural(total, "card")} in the commander and main boards (exact). ${GROUP_NOTE}`), toggle];
      for (const group of names) {
        const entries = groups.get(group);
        const count = entries.reduce((n, e) => n + e.quantity, 0);
        body.push(h("h3", {}, `${group} (${count})`));
        const shown = cardGroupsShown.has(group) ? entries : entries.slice(0, 12);
        body.push(table(null, ["Qty", "Card", "Play rate in the field", "Rating", "Win difference"], shown.map(entry => cardRow(entry, rows.get(front(entry.name))))));
        if (entries.length > shown.length)
          body.push(h("button", { type: "button", class: "btn small show-all", onclick: () => { cardGroupsShown.add(group); renderCards(); } },
            `Show all ${plural(entries.length, "card")} in ${group}`));
      }
      fill("cards", ...body);
    }

    function cardRow(entry, row) {
      const button = h("button", { type: "button", class: "link card-name", onclick: event => openCard(entry.name, event.currentTarget) }, entry.name);
      if (!data.ratings) return [String(entry.quantity), button, h("span", { class: "muted" }, "loading…"), "", ""];
      if (!row) return [String(entry.quantity), button, na("not rated: basic lands, commanders and extra boards have no row"), na("not rated"), na("not rated")];
      const sample = `${row.decks_with} of ${row.decks_with + row.decks_without} decks`;
      return [String(entry.quantity), button,
        row.play_rate === null ? na("no decks in the field") : figure(pct(row.play_rate), "counted", sample),
        h("span", { title: row.reasons.join(" ") }, row.rating, h("span", { class: "sample" }, "estimate")),
        deltaFigure(row.win_delta, `${row.decks_with} decks with, ${row.decks_without} without`, row.reasons[0])];
    }

    async function openCard(cardName, opener) {
      App.openPanel(opener, h("h2", {}, cardName), h("p", { class: "muted" }, "Loading…"));
      try {
        const detail = await get(`/api/analysis/card?${refQuery}&name=${enc(cardName)}`);
        if (document.getElementById("panel").hidden) return; // the owner closed it while the card was loading
        App.openPanel(opener, h("h2", {}, detail.card.name), ...cardPanel(detail));
      } catch (error) {
        if (document.getElementById("panel").hidden) return;
        App.openPanel(opener, h("h2", {}, cardName), errorBox(error));
      }
    }

    /* ---- complete tournament lists of this commander, for opening or comparing ---- */
    function renderBestLists() {
      const lists = (data.summary && data.summary.best_lists) || [];
      const body = [h("p", { class: "muted" }, "Complete tournament lists of this commander, ordered by tournament size, then wins (counted). This is not a ranking of verified cut finishes. Open one as a read-only 100-card preview, or compare it with the list you are viewing.")];
      if (!lists.length) body.push(h("p", { class: "empty" }, na("no complete deck lists of this commander in the window")));
      else body.push(h("div", { class: "tablewrap" }, table(null, ["Player", "Tournament", "Date", "Size", "Record", "Cut", ""], lists.map(item => [
        item.player || na("unknown player"),
        item.tournament,
        item.started || na("undated"),
        String(item.tournament_size),
        item.record === null ? na("no record") : item.record,
        item.cut === true ? h("span", { class: "cut" }, "verified cut")
          : item.cut === false ? h("span", { class: "muted" }, "missed cut")
            : h("span", { class: "muted" }, "cut unknown"),
        h("span", { class: "row" },
          h("button", { type: "button", class: "btn small open-list", onclick: () => useList(item, false) }, "Open"),
          h("button", { type: "button", class: "btn small compare-list", onclick: () => useList(item, true) }, "Compare")),
      ]))));
      fill("bestlists", ...body);
    }

    async function useList(item, compare) {
      try {
        const entry = await get(`/api/decks/entry?tid=${enc(item.tid)}&player=${enc(item.player_id)}`);
        sessionStorage.setItem(`cedh.preview.${entry.token}`, JSON.stringify(entry));
        App.setProvenance(null);
        if (!compare) {
          location.hash = `#/preview/${enc(entry.token)}`;
          return;
        }
        const first = isPreview ? `preview:${token}` : id;
        const q = new URLSearchParams({ first, second: `preview:${entry.token}` });
        if (!isPreview && version !== null) q.set("first_version", String(version));
        location.hash = `#/compare?${q}`;
      } catch (error) { fill("bestlists", errorBox(error)); }
    }

    /* ---- legality ---- */
    function renderLegality() {
      const body = [];
      if (legal === null) body.push(h("p", { class: "note" }, `Legality is unknown: ${unavailable}`));
      else body.push(h("p", { id: "legal-state", class: legal ? "ok" : "note" }, legal ? "No legality warnings (counted)." : `${plural(warnings.length, "legality warning")}: warned, never blocked.`));
      if (warnings && warnings.length) body.push(h("ul", { class: "plain warnlist", id: "warnings" }, warnings.map(w => h("li", {}, w.card ? `${w.card}: ` : "", w.detail))));
      if (deck.warnings && deck.warnings.length) body.push(h("p", { class: "muted" }, "Import notes: ", deck.warnings.join(" ")));
      fill("legality", ...body);
    }

    /* ---- ratings ---- */
    function renderRatings() {
      const r = data.ratings;
      const body = [h("p", { class: "muted" }, `The field: ${plural(r.field.decks, "deck")} of this commander (counted), ${plural(r.field.games, "game")}, ${r.field.players} players. Ratings are estimates; a difference is associated with a card, never caused by it.`)];
      if (r.field.field_warning) body.push(h("p", { class: "note" }, r.field.field_warning));
      if (!r.ratings.length) body.push(h("p", { class: "muted" }, na("no cards of this deck could be rated")));
      else if (r.charts && r.charts[0]) body.push(Charts.fromDict(r.charts[0]));
      if (r.ratings.length) body.push(table(null, ["Card", "Decks with / without", "Play rate", "Win rate with", "Win rate without", "Win difference", "Top-cut difference", "Rating"], r.ratings.map(row => [
        h("button", { type: "button", class: "link", onclick: e => openCard(row.name, e.currentTarget) }, row.name),
        `${row.decks_with} / ${row.decks_without}`,
        row.play_rate === null ? na("no field") : figure(pct(row.play_rate), "counted"),
        row.win_rate_with === null ? na(why(row)) : figure(pct(row.win_rate_with), "estimate", `${row.games_with} games`),
        row.win_rate_without === null ? na(why(row)) : figure(pct(row.win_rate_without), "estimate", `${row.games_without} games`),
        deltaFigure(row.win_delta, `${row.decks_with} with, ${row.decks_without} without`, row.reasons[0]),
        deltaFigure(row.cut_delta, `${row.decks_with} with, ${row.decks_without} without`, row.reasons[0]),
        h("span", { title: row.reasons.join(" ") }, row.rating),
      ])));
      fill("ratings", ...body);
    }

    function renderInsights() {
      const i = data.ratings.insights;
      const body = [];
      if (i.note) body.push(h("p", { class: "note" }, i.note));
      for (const [key, title] of [["high_performers", "High Performers"], ["hidden_gems", "Hidden Gems"], ["consider_cutting", "Consider Cutting"], ["popular_missing", "Popular Cards Missing"]]) {
        const items = i[key];
        body.push(h("h3", {}, `${title} (${i.totals[key]})`), h("p", { class: "muted" }, i.rules[title] || ""));
        if (!items.length) body.push(h("p", {}, na("none in this deck's field")));
        else body.push(h("ul", { class: "plain" }, items.map(item => h("li", {},
          h("button", { type: "button", class: "link", onclick: e => openCard(item.name, e.currentTarget) }, item.name), ": ",
          item.play_rate === null ? na("no field") : figure(pct(item.play_rate), "counted", `${item.decks_with} decks`), " ",
          deltaFigure(item.win_delta, `${item.decks_with} decks with the card`, "win-rate difference not available"),
          h("div", { class: "muted" }, item.reason || "")))));
        if (items.length < i.totals[key]) body.push(h("p", { class: "muted" }, `Showing ${items.length} of ${i.totals[key]}.`));
      }
      if (i.unrated_in_deck) body.push(h("p", { class: "muted" }, `${plural(i.unrated_in_deck, "card")} of the deck had too little data to be rated.`));
      fill("insights", ...body);
    }

    /* ---- combos ---- */
    async function renderCombos() {
      let own = data.ratings.deck_combos;
      if (!own) {
        fill("combos", h("p", { class: "muted" }, "Asking for the deck's combos…"));
        try { own = (await get(`/api/analysis/combos?${refQuery}`)).combos; } catch (error) { fill("combos", errorBox(error)); return; }
      }
      if (own.reason) { fill("combos", h("p", { class: "note" }, na(own.reason))); return; }
      const body = [h("p", { class: "muted" }, `From ${own.source}, retrieved ${own.retrieved_at.slice(0, 10)}. Figures are counted over ${plural(own.field_decks, "field deck")} of this commander; win rates are estimates and associated with the combo, not caused by it.`),
        h("p", {}, `Counts: ${own.counts.included} in the deck, ${own.counts.one_missing} one card away, ${own.counts.two_missing} two cards away`, h("span", { class: "kind kind-counted" }, "counted"))];
      for (const [key, title] of [["included", "In the deck"], ["one_missing", "One card away"], ["two_missing", "Two cards away"]]) {
        const items = own[key];
        body.push(h("h3", {}, `${title} (${items.length})`));
        if (!items.length) { body.push(h("p", {}, na("none"))); continue; }
        const page = comboPages[key] || 0;
        const pages = Math.ceil(items.length / 8);
        body.push(h("ul", { class: "plain combo-list" }, items.slice(page * 8, page * 8 + 8).map(comboItem)));
        body.push(App.pagerNav(page, pages, next => { comboPages[key] = next; renderCombos(); }, `${title} pages`));
      }
      fill("combos", ...body);
    }

    function cardThumbButton(name) {
      return h("button", { type: "button", class: "thumbbtn", "aria-label": `Show ${name} details`, onclick: event => openCard(name, event.currentTarget) }, thumb(name));
    }

    function thumb(name) {
      const front = name.split(" // ")[0];
      if (thumbCache.has(name)) return thumbImg(front, thumbCache.get(name));
      const holder = h("span", { class: "badge", role: "img", "aria-label": `${front} thumbnail loading` }, front.slice(0, 14));
      thumbCache.set(name, null);
      get(`/api/analysis/card?${refQuery}&name=${enc(name)}`).then(detail => {
        const card = detail.card && detail.card.found ? detail.card : null;
        thumbCache.set(name, card);
        holder.replaceChildren(thumbImg(front, card));
      }).catch(() => { /* the name badge stays */ });
      return holder;
    }

    function thumbImg(front, card) {
      if (!card || !card.image_uri) return h("span", { class: "combo-thumb", "data-placeholder": "true", "aria-hidden": "true", title: front });
      const img = h("img", { class: "combo-thumb", src: card.image_uri, alt: "", loading: "lazy", width: "35", height: "49", title: front });
      img.onerror = () => img.replaceWith(h("span", { class: "combo-thumb", "data-placeholder": "true", "aria-hidden": "true", title: front }));
      return img;
    }

    function comboItem(item) {
      const f = item.field;
      const line = h("div", { class: "combo-cards" },
        item.cards.map(cardThumbButton),
        h("strong", {}, item.cards.join(" + ")),
        item.templates.length ? h("em", {}, ` + ${item.templates.join(", ")}`) : "",
        " ", h("span", { class: "badge" }, item.status));
      const rows = [];
      if (item.missing.length) rows.push(h("div", {}, "Missing: ", item.missing.map(m => `${m.name} (${m.play_rate === null ? "no field figure" : `${pct(m.play_rate)} of decks`}${m.rating ? `, rated ${m.rating}` : ""})`).join("; ")));
      if (f) {
        rows.push(h("div", {}, `Played in `, figure(`${f.matching_decks} of ${f.field_decks} decks`, "counted", `${f.players} players, ${f.evidence} evidence`), " ", f.play_rate === null ? "" : pct(f.play_rate)));
        if (f.win_rate) rows.push(h("div", {}, "Win rate with the combo ", rateFigure(f.win_rate.matching), " · without ", rateFigure(f.win_rate.rest)));
        if (f.produces && f.produces.length) rows.push(h("div", { class: "muted" }, `Produces: ${f.produces.join("; ")}`));
        if (f.steps) rows.push(h("details", {}, h("summary", {}, "Steps"), h("div", { class: "oracle" }, f.steps)));
        if (f.note) rows.push(h("div", { class: "note" }, f.note));
      } else rows.push(h("div", {}, na("no field figure for this combo")));
      return h("li", {}, line, ...rows);
    }

    /* ---- composition ---- */
    function renderComposition() {
      const c = data.ratings.composition;
      if (!c) { fill("composition", h("p", { class: "note" }, na(`field under 30 decks (${data.ratings.field.decks} decks), too small to compare`))); return; }
      const body = [h("p", { class: "muted" }, `${c.rule}. Compared with ${plural(c.compared, "field deck")} of ${c.decks} (counted); where the deck sits is a position, not advice.`)];
      if (c.reason) body.push(h("p", { class: "note" }, na(c.reason)));
      if (c.own_missing.length) body.push(h("p", { class: "note" }, `Cards of this deck without card data, so no position is given: ${c.own_missing.join(", ")}`));
      const charts = (data.ratings && data.ratings.charts) || [];
      const curveChart = charts.find(chart => chart.kind === "curve_with_band");
      const typesChart = charts.find(chart => chart.kind === "composition_bars");
      if (typesChart) body.push(Charts.fromDict(typesChart));
      if (curveChart) body.push(Charts.fromDict(curveChart));
      if (!charts.length) {
        const curveRows = c.rows.filter(r => /^Mana value/.test(r.label));
        const otherRows = c.rows.filter(r => !/^Mana value/.test(r.label));
        if (otherRows.length) body.push(Charts.bands(otherRows, "Card types, lands and mana value against the field"));
        if (data.stats && curveRows.length) body.push(Charts.curve(data.stats.composition.curve, curveRows));
      }
      fill("composition", ...body);
    }

    /* ---- associations ---- */
    function renderAssociations() {
      const a = data.ratings.associations;
      const body = [];
      const pairs = a.pairs;
      if (pairs) {
        body.push(h("h3", {}, "Card pairs"), h("p", { class: "muted" }, `${pairs.tests_run} pairs tested, ${pairs.confirmed} confirmed on a second half of the decks (estimates, ${pairs.wording}).`));
        if (pairs.note) body.push(h("p", { class: "note" }, pairs.note));
        const shown = pairs.findings.filter(f => f.confirmed).slice(0, 10);
        body.push(shown.length ? h("ul", { class: "plain" }, shown.map(f => h("li", {}, h("strong", {}, f.label), ": ", f.reason, " ", figure(`lift ${f.lift === null || f.lift === undefined ? "n/a" : f.lift.toFixed(2)}`, "estimate", `${f.field_size} decks`)))) : h("p", {}, na("no confirmed pair findings")));
        if (pairs.confirmed > shown.length) body.push(h("p", { class: "muted" }, `Showing ${shown.length} of ${pairs.confirmed}.`));
      } else body.push(h("p", {}, na("associations need a field of at least 30 decks")));
      if (a.combos_unavailable) body.push(h("p", { class: "note" }, `Combo associations unavailable: ${a.combos_unavailable}`));
      if (a.builds.length) {
        body.push(h("h3", {}, "Builds in the field"), h("p", { class: "muted" }, `Closest to this deck: ${a.closest_build || "n/a"}`));
        body.push(table(null, ["Build", "Decks", "Share of field", "Win rate", "Defining cards"], a.builds.map(b => [
          b.label, figure(String(b.decks), "counted"), figure(pct(b.share_of_field), "counted"), rateFigure({ value: b.win_rate, low: b.win_interval && b.win_interval[0], high: b.win_interval && b.win_interval[1], numerator: "", denominator: b.games, players: 1 }, `${b.games} games`),
          b.defining_cards.slice(0, 6).join(", ")])));
      }
      fill("associations", ...body);
    }

    /* ---- mana and hands ---- */
    function renderMana() {
      const s = data.stats;
      const body = [];
      const c = s.composition;
      body.push(h("h3", {}, "Composition"), h("p", {}, `${plural(c.lands, "land")} and ${plural(c.nonlands, "nonland card")}, average mana value of the nonland cards `,
        c.average_mana_value === null ? na("no nonland cards") : figure(c.average_mana_value.toFixed(2), c.basis)));
      body.push(table(null, ["Card type", "Cards"], Object.entries(c.types).map(([k, v]) => [k, figure(String(v), c.basis)])));
      if (c.missing.length) body.push(h("p", { class: "note" }, `Cards without card data are left out: ${c.missing.join(", ")}`));
      if (!data.ratings || !data.ratings.composition) body.push(Charts.curve(c.curve, []));
      const m = s.mana;
      const colors = Object.keys(m.pips);
      body.push(h("h3", {}, "Mana"), table(null, ["Color", "Pips", "Share of pips", "Land sources", "All sources", "Share of sources"], colors.map(k => [
        k, figure(String(m.pips[k]), m.basis), m.pip_share[k] === null ? na("no colored pips") : figure(pct(m.pip_share[k]), m.basis),
        String(m.land_sources[k]), String(m.all_sources[k]), m.source_share[k] === null ? na("no sources") : pct(m.source_share[k])])));
      if (m.lands_without_production.length) body.push(h("p", { class: "muted" }, `Lands with no known mana: ${m.lands_without_production.join(", ")}`));
      if (s.playable) {
        const play = s.playable;
        body.push(h("h3", {}, "Playable sources"), h("p", { class: "muted" }, play.note));
        body.push(h("div", { class: "tablewrap" }, table(null, ["Card", "Kind", "Colors", "Copies", "Note"], play.rows.map(row => [row.name, row.kind, (row.colors || []).join("") || "—", String(row.quantity), row.note]))));
        body.push(h("p", {}, "Five-color source counts: ", Object.entries(play.five_color).map(([k, v]) => `${k} ${v}`).join(", "),
          ". Commander identity ", (play.commander_identity.colors || []).join("") || "n/a", ": ",
          Object.entries(play.commander_identity.sources || {}).map(([k, v]) => `${k} ${v}`).join(", ") || "n/a"));
        if (play.unresolved.length) body.push(h("p", { class: "note" }, `Unresolved names: ${play.unresolved.join(", ")}`));
      }
      const hd = s.hands;
      body.push(h("h3", {}, "Opening hands"), h("p", { class: "muted" }, hd.keepable_rule));
      if (hd.distribution) {
        body.push(Charts.bars(Object.entries(hd.distribution).map(([k, v]) => ({ label: `${k} lands in 7 cards`, value: v })), "Chance of each land count in an opening hand"));
        body.push(h("p", {}, "Keepable hand ", figure(pct(hd.keepable), hd.basis, `${hd.lands} lands, ${hd.other_sources} other sources in ${hd.library + hd.hand} cards`), " · four or more lands ", figure(pct(hd.four_or_more), hd.basis)));
      } else body.push(h("p", {}, na(hd.missing.length ? `cards without card data: ${hd.missing.join(", ")}` : "no hand figures")));
      const p = s.profile;
      body.push(h("h3", {}, "Profile"), table(null, ["Figure", "Value"], [
        ["Fast mana", figure(String(p.fast_mana), p.basis)], ["Ramp", figure(String(p.ramp), p.basis)], ["Card draw", figure(String(p.draw), p.basis)],
        ["Interaction", figure(String(p.interaction), p.basis)], ["Free interaction", figure(String(p.free_interaction), p.basis)],
        ["Two-card combos", p.two_card_combos === null ? na("the deck's combo request failed") : figure(String(p.two_card_combos), p.basis)]]));
      if (s.play_style) body.push(h("p", {}, "Play style reading: ", figure(s.play_style.label, s.play_style.basis, `confidence ${s.play_style.confidence}`), h("span", { class: "muted" }, ` ${s.play_style.reasons.join(" ")}`)));
      const lab = h("div", { id: "casting-lab" });
      const seed = h("input", { type: "number", id: "lab-seed", value: "1", "aria-label": "Casting lab seed" });
      const run = h("button", { type: "button", id: "lab-run" }, "Run casting lab");
      run.onclick = async () => {
        lab.replaceChildren(h("p", { class: "muted" }, "Running seeded trials…"));
        try {
          const report = await post("/api/casting-lab", { deck, seed: Number(seed.value), trials: 2000, mulligan: true });
          if (report.keepable === null) lab.replaceChildren(h("p", {}, na((report.reason || "unsupported").replace(/^n\/a \(|\)$/g, ""))));
          else {
            const curve = (report.on_curve || []).map(row => [
              `Turn ${row.turn} on the play`,
              figure(pct(row.rate), "estimate", row.sample),
              `${pct(row.low)} to ${pct(row.high)}`,
            ]);
            lab.replaceChildren(
              h("p", {}, "Keepable after London mulligans ", figure(pct(report.keepable), "estimate", report.sample || `${report.trials} trials, seed ${report.seed}`),
                report.low === null ? "" : ` likely ${pct(report.low)} to ${pct(report.high)}`),
              h("p", { class: "muted" }, report.rules),
              curve.length ? h("div", { class: "tablewrap" }, table(null, ["On-curve", "Estimate", "Likely range"], curve)) : "",
              report.excluded && report.excluded.length ? h("p", { class: "note" }, `Excluded or caveated: ${report.excluded.join(", ")}`) : "",
              ...(report.notes || []).map(note => h("p", { class: "muted" }, note)),
            );
          }
        } catch (error) { lab.replaceChildren(errorBox(error)); }
      };
      body.push(h("h3", {}, "Casting lab"), h("p", { class: "muted" }, "Optional estimate. Exact opening-hand odds stay above. Unsupported restrictions return n/a."), h("div", { class: "row" }, seed, run), lab);
      fill("mana", ...body);
    }
  }

  /* The card detail panel: Oracle text, the rating line with its samples, and the card's use in the field. */
  function cardPanel(detail) {
    const c = detail.card, u = detail.usage;
    const out = [];
    if (!c.found) out.push(h("p", { class: "note" }, na(c.reason)));
    else out.push(h("div", { class: "panel-art" }, cardImage(c)), h("p", {}, `${c.mana_cost || ""} ${c.type_line}`), h("div", { class: "oracle" }, c.oracle_text || "(no rules text)"),
      h("p", { class: "muted" }, `Commander legality: ${(c.legalities && c.legalities.commander) || "unknown"}; colour identity: ${c.color_identity.join("") || "colourless"}`));
    out.push(h("h3", {}, "In this deck's field"));
    if (!u) out.push(h("p", {}, na(detail.usage_reason || "no field figures")));
    else {
      const decks = u.decks_with + u.decks_without;
      out.push(h("ul", { class: "plain", id: "card-usage" },
        h("li", {}, "Rating: ", h("strong", {}, u.rating), h("span", { class: "kind kind-estimate" }, "estimate")),
        h("li", {}, "Play rate: ", u.play_rate === null ? na("no decks") : figure(pct(u.play_rate), "counted", `${u.decks_with} of ${decks} decks`)),
        h("li", {}, "Win rate with the card: ", u.win_rate_with === null ? na(why(u)) : figure(pct(u.win_rate_with), "estimate", `${u.games_with} games`)),
        h("li", {}, "Win rate without: ", u.win_rate_without === null ? na(why(u)) : figure(pct(u.win_rate_without), "estimate", `${u.games_without} games`)),
        h("li", {}, "Win difference: ", deltaFigure(u.win_delta, `${u.decks_with} with, ${u.decks_without} without`, "not available")),
        h("li", {}, "Top-cut difference: ", deltaFigure(u.cut_delta, `${u.decks_with} with, ${u.decks_without} without`, "not available"))));
      if (u.reasons.length) out.push(h("p", { class: "muted" }, u.reasons.join(" ")));
    }
    out.push(h("p", { class: "muted" }, `Window: ${detail.provenance.window.start || "n/a"} to ${detail.provenance.window.end || "n/a"}.`));
    return out;
  }
})();
