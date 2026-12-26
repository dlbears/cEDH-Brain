"use strict";
/* The package, threat and comparison screens, and the start of the page. */
(() => {
  const { h, get, post, enc, na, pct, pts, signed, figure, interval, rateFigure, table, errorBox, plural, kindTag } = App;

  const lines = text => text.split("\n").map(x => x.trim()).filter(Boolean);
  const ratePct = (fig, noun) => (fig.value === null ? na(`no ${noun}`) : figure(pct(fig.value), "estimate", `${fig.numerator} of ${fig.denominator}`, interval(fig.low, fig.high, pct)));

  /* A comparison of two figures: the unit decides how a value reads (win rates are fractions, scores are points). */
  function comparisonRows(label, cmp, unit) {
    const show = unit === "rate" ? v => pct(v) : v => v.toFixed(1);
    const diff = d => (d.value === null ? na(d.reason) : figure(unit === "rate" ? `${signed(d.value * 100)} points` : `${signed(d.value)} score points`, "estimate", "", interval(d.low, d.high, v => (unit === "rate" ? `${signed(v * 100)} points` : signed(v)))));
    const fig = f => (f.value === null ? na(f.players === 0 ? "no decks on this side" : "no games with a known record") : figure(show(f.value), "estimate", unit === "rate" ? `${f.numerator} of ${f.denominator}, ${f.players} players` : `${f.players} players`, interval(f.low, f.high, show)));
    return [label, fig(cmp.matching), fig(cmp.rest), diff(cmp.difference), cmp.field_average ? fig(cmp.field_average) : ""];
  }

  /* ------------------------------------------------------------ package */

  App.screens.package = async (args, query) => {
    const listing = await get("/api/decks");
    const commander = h("input", { type: "text", id: "p-commander", name: "commander", value: query.get("commander") || "" });
    const include = h("textarea", { id: "p-include", name: "include", rows: 4, "aria-label": "Cards every matching deck holds, one per line" }, query.getAll("include").join("\n"));
    const exclude = h("textarea", { id: "p-exclude", name: "exclude", rows: 4, "aria-label": "Cards no matching deck holds, one per line" }, query.getAll("exclude").join("\n"));
    const any = h("textarea", { id: "p-any", name: "any", rows: 4, "aria-label": "Cards shown but never a filter, one per line" }, query.getAll("any").join("\n"));
    const deck = h("select", { id: "p-deck", name: "deck" }, h("option", { value: "" }, "none"), ...listing.decks.map(d => h("option", { value: d.id, selected: query.get("deck") === d.id }, App.deckOptionLabel(d, listing.decks))));
    const form = h("form", { id: "package-form" },
      h("div", { class: "row" }, h("label", {}, "Commander, or a partner pair as “A / B”", commander), h("label", {}, "Or the commander and cards of a saved deck", deck)),
      h("div", { class: "row" }, h("label", {}, "Include (the deck holds all)", include), h("label", {}, "Exclude (the deck holds none)", exclude), h("label", {}, "Any (shown, never a filter)", any)),
      h("p", { class: "muted" }, "Without include or exclude cards, a saved deck's non-basic main-deck cards are the include list, so a whole list usually matches no deck."),
      h("div", { class: "row" }, h("button", { type: "submit", class: "primary" }, "Analyse the package")));
    form.onsubmit = event => {
      event.preventDefault();
      const q = new URLSearchParams();
      if (commander.value.trim()) q.set("commander", commander.value.trim());
      if (deck.value) q.set("deck", deck.value);
      lines(include.value).forEach(x => q.append("include", x));
      lines(exclude.value).forEach(x => q.append("exclude", x));
      lines(any.value).forEach(x => q.append("any", x));
      location.hash = `#/package?${q}`;
      if (location.hash === `#/package?${q}`) App.route();
    };
    const result = h("div", { id: "package-result" });
    if (query.get("commander") || query.get("deck")) {
      try {
        const q = new URLSearchParams();
        for (const key of ["commander", "deck"]) if (query.get(key)) q.set(key, query.get(key));
        for (const key of ["include", "exclude", "any"]) query.getAll(key).forEach(x => q.append(key, x));
        const report = await get(`/api/analysis/package?${q}&${App.filterQuery()}`);
        App.setProvenance(report.provenance);
        result.append(packageReport(report));
      } catch (error) { result.append(errorBox(error)); }
    }
    return h("div", {}, h("h1", {}, "Package analysis"), h("p", { class: "muted" }, "Decks of one commander that hold (and do not hold) some cards, against the rest of the field. Differences are associated with the package, not caused by it."), form, result);
  };

  function packageReport(r) {
    const p = r.package, f = r.filter, m = r.matching_versus_rest;
    const out = h("div", {});
    const stat = (label, value, sub, kind, title) => h("div", { class: "stat cell", title },
      h("div", { class: "label" }, label),
      h("div", { class: "value" }, value, kind ? h("span", { class: `kind kind-${kind}` }, kind) : ""),
      sub ? h("div", { class: "sub" }, sub) : "");
    const winDelta = m.win_rate.difference, convDelta = m.conversion_score.difference;
    out.append(h("div", { class: "package-hero" },
      h("h2", { class: "page-title" }, f.include.length ? `${f.include.length}-card package` : "Package analysis"),
      h("p", { class: "page-sub" }, "Statistics in ", h("strong", {}, r.commander)),
      h("div", { class: "stat-row" },
        stat("Sample Size", String(p.games), `${p.players} players · ${p.matching_decks} of ${p.field_decks} matching decks`, "counted"),
        stat("Inclusion Rate", p.share.value === null ? App.na("the field has no decks") : `${(p.share.value * 100).toFixed(1)}%`,
          p.share.value === null ? "" : "of this commander's decks", "counted"),
        stat("Win Rate", m.win_rate.matching.value === null ? App.na("no games with a known record") : `${(m.win_rate.matching.value * 100).toFixed(1)}%`,
          winDelta.value === null ? winDelta.reason : `${App.signed(winDelta.value * 100)} percentage points matching vs rest`, "estimate",
          App.interval(m.win_rate.matching.low, m.win_rate.matching.high, App.pct)),
        stat("Conv. Score", m.conversion_score.matching.value === null ? App.na("no entries with a known top cut") : m.conversion_score.matching.value.toFixed(0),
          convDelta.value === null ? convDelta.reason : `${App.signed(convDelta.value)} matching vs rest`, "estimate",
          App.interval(m.conversion_score.matching.low, m.conversion_score.matching.high, v => v.toFixed(0))))),
      h("p", { id: "package-filter" }, `Includes: ${f.include.join(", ") || "n/a (none named)"}; excludes: ${f.exclude.join(", ") || "none"}; any: ${f.any.join(", ") || "none"}${f.from_deck ? " (the include list is the deck's non-basic cards)" : ""}.`));
    if (p.matching_decks === 0) {
      const smaller = (f.include || []).slice(0, 1);
      const q = new URLSearchParams();
      if (r.commander) q.set("commander", r.commander);
      smaller.forEach(card => q.append("include", card));
      out.append(h("p", { class: "note", id: "zero-match" },
        "No field deck holds every tracked nonbasic name in this package. That is a match count, not a performance of zero. ",
        smaller.length ? h("a", { href: `#/package?${q}` }, "Analyse a smaller package") : "Name fewer include cards to compare a smaller package.",
        " The field average stays separate from the matching-versus-rest difference."));
    }
    out.append(h("h3", {}, "Decks that match"), h("div", { class: "tablewrap" }, table(null, ["Figure", "Value"], [
      ["Matching decks", figure(`${p.matching_decks} of ${p.field_decks}`, "counted", "decks of this commander in the window")],
      ["Share of the field's decks", p.share.value === null ? na("the field has no decks") : figure(pct(p.share.value), "counted")],
      ["Players / games", `${p.players} players, ${p.games} games`],
      ["Evidence", p.evidence ? h("span", { class: "figure" }, h("strong", {}, p.evidence), h("span", { class: "sample" }, p.evidence_rule)) : na("no matching decks")]])));
    if (Object.keys(p.any_decks).length) out.append(table(null, ["Card shown", "Matching decks holding it"], Object.entries(p.any_decks).map(([k, v]) => [k, figure(String(v), "counted")])));
    if (p.never_seen.length) out.append(h("p", { class: "note" }, `Never seen in this commander's decks: ${p.never_seen.join(", ")}`));
    for (const note of p.notes) out.append(h("p", { class: "note" }, note));
    out.append(h("h3", {}, "Matching decks against the rest"), h("p", { class: "muted" }, m.reading),
      h("div", { class: "tablewrap" }, table(null, ["", "Matching decks", "Rest of the field", "Difference", "Field average"], [comparisonRows("Win rate", m.win_rate, "rate"), comparisonRows("Conversion score", m.conversion_score, "score")])));
    const t = r.trend;
    out.append(h("h3", {}, "Trend"), h("p", { class: "muted" }, t.rule));
    if (t.slices.length) out.append(Charts.trend(t.slices.map(s => ({ label: s.from.slice(5), series: { "Share of decks holding the package": s.inclusion.value, "Win rate of matching decks": s.win_rate_matching.value } })), ["Share of decks holding the package", "Win rate of matching decks"], "Trend by 30-day slice (counted)"));
    else out.append(h("p", {}, na("no dated decks")));
    out.append(h("h3", {}, "Best results"));
    out.append(r.best_results.length ? h("div", { class: "tablewrap" }, table(null, ["Tournament", "Date", "Players", "Player", "Record"], r.best_results.map(b => [b.tournament, b.started || na("undated"), String(b.tournament_size), b.player || na("unknown"), `${b.wins}-${b.losses}-${b.draws}`]))) : h("p", {}, na("no matching decks with a result")));
    out.append(h("h3", {}, "Other commanders playing this package"), h("p", { class: "muted" }, r.elsewhere.reason));
    out.append(r.elsewhere.rows.length ? h("div", { class: "tablewrap" }, table(null, ["Commander", "Matching decks", "Play rate", "Win rate (matching / rest / difference)", "Evidence"], r.elsewhere.rows.map(row => [
      row.label, figure(`${row.matching_decks} of ${row.field_decks}`, "counted"), row.play_rate === null ? na("no decks") : pct(row.play_rate),
      h("span", {}, ratePct(row.win_rate.matching, "games"), " / ", ratePct(row.win_rate.rest, "games"), " / ", row.win_rate.difference.value === null ? na(row.win_rate.difference.reason) : `${signed(row.win_rate.difference.value * 100)} points`),
      row.evidence || na("none")]))) : h("p", {}, na("no other commander holds this package")));
    out.append(h("p", { class: "muted" }, r.credits.join(". ")));
    return out;
  }

  /* ------------------------------------------------------------ threat */

  App.screens.threat = async (args, query) => {
    const labels = query.getAll("c");
    const inputs = [0, 1, 2, 3].map(i => h("input", { type: "text", id: `t-c${i + 1}`, name: `c${i + 1}`, value: labels[i] || "", "aria-label": `Commander ${i + 1}` }));
    const form = h("form", { id: "threat-form" }, h("div", { class: "row" }, inputs.map((input, i) => h("label", {}, `Commander ${i + 1}`, input))),
      h("p", { class: "muted" }, "One to four commanders, a partner pair as “A / B”. Each is read in its own field over the same window."),
      h("div", { class: "row" }, h("button", { type: "submit", class: "primary" }, "Analyse the pod")));
    form.onsubmit = event => {
      event.preventDefault();
      const q = new URLSearchParams();
      inputs.map(i => i.value.trim()).filter(Boolean).forEach(x => q.append("c", x));
      if (App.filters.since_days === null) q.set("all_time", "1");
      else q.set("since_days", String(App.filters.since_days));
      if (App.filters.min_players) q.set("min_players", String(App.filters.min_players));
      location.hash = `#/threat?${q}`;
      if (location.hash === `#/threat?${q}`) App.route();
    };
    const result = h("div", { id: "threat-result" });
    if (labels.length) {
      try {
        const q = new URLSearchParams();
        labels.forEach(x => q.append("commander", x));
        const report = await get(`/api/analysis/threat?${q}&${App.filterQuery()}`);
        App.setProvenance(report.provenance);
        result.append(threatReport(report));
      } catch (error) { result.append(errorBox(error)); }
    }
    return h("div", {}, h("h1", {}, "Pod threat analysis"), form, result);
  };

  function threatReport(r) {
    const out = h("div", {});
    out.append(h("p", { class: "muted" }, r.reading), h("p", { class: "muted" }, `Basis: ${r.basis}.`));
    const panels = r.threats.map(t => threatPanel(t)).concat([sharedPanel(r.shared)]);
    const names = r.threats.map(t => t.commander).concat(["Shared combos"]);
    const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Commanders of the pod" });
    const buttons = names.map((name, i) => h("button", { type: "button", role: "tab", id: `tab-${i}`, "aria-selected": String(i === 0), "aria-controls": `tabpanel-${i}`, onclick: () => select(i) }, name));
    tabs.append(...buttons);
    const holders = panels.map((panel, i) => h("div", { role: "tabpanel", id: `tabpanel-${i}`, "aria-labelledby": `tab-${i}`, hidden: i !== 0 }, panel));
    function select(index) {
      buttons.forEach((b, i) => { b.setAttribute("aria-selected", String(i === index)); holders[i].hidden = i !== index; });
    }
    tabs.onkeydown = event => {
      const now = buttons.findIndex(b => b.getAttribute("aria-selected") === "true");
      const next = event.key === "ArrowRight" ? (now + 1) % buttons.length : event.key === "ArrowLeft" ? (now + buttons.length - 1) % buttons.length : null;
      if (next !== null) { select(next); buttons[next].focus(); event.preventDefault(); }
    };
    out.append(tabs, ...holders);
    return out;
  }

  function threatPanel(t) {
    const out = h("div", {});
    out.append(h("h2", {}, t.commander), table(null, ["Figure", "Value"], [
      ["This commander's complete lists", figure(String(t.field_decks), "counted")],
      ["Complete lists in the window", figure(String(t.complete_lists_in_window || t.decks_with_list), "counted")],
      ["Meta share", t.meta_share.value === null ? na("no complete lists") : figure(pct(t.meta_share.value), "counted", `${t.field_decks} of ${t.complete_lists_in_window || t.decks_with_list} complete lists in the window`)]]));
    out.append(h("h3", {}, "What this commander's decks can win with"));
    out.append(t.win_conditions_reason ? h("p", {}, na(t.win_conditions_reason)) : t.win_conditions.length ? table(null, ["Win condition", "Combos", "Decks"], t.win_conditions.map(w => [w.feature, figure(String(w.combos), "counted"), figure(String(w.decks), "counted")])) : h("p", {}, na("no win conditions")));
    const c = t.combos;
    out.append(h("h3", {}, "Combos played"), h("p", { class: "muted" }, c.reading));
    if (c.reason) { out.append(h("p", { class: "note" }, na(`combo cache unavailable: ${c.reason}`))); return out; }
    out.append(h("p", {}, `${c.counts.played} played of ${c.counts.combos} known combos; ${c.counts.unplayed} not played`, kindTag("counted")));
    const basics = new Set(["Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"]);
    const packageHref = cards => {
      const q = new URLSearchParams({ commander: t.commander });
      const commanders = new Set((t.commanders || [t.commander]).map(name => name.split(" // ")[0].trim()));
      cards.map(name => name.split(" // ")[0].trim()).filter(name => name && !basics.has(name) && !commanders.has(name)).forEach(name => q.append("include", name));
      if (App.filters.since_days === null) q.set("all_time", "1");
      else q.set("since_days", String(App.filters.since_days));
      if (App.filters.min_players) q.set("min_players", String(App.filters.min_players));
      return `#/package?${q}`;
    };
    const detail = row => {
      const win = row.win_rate && row.win_rate.difference;
      const cut = row.conversion_score && row.conversion_score.difference;
      return h("details", { class: "combo-detail" },
        h("summary", {}, row.cards.join(" + ")),
        h("p", {}, `Decks playing it: `, figure(`${row.matching_decks} of ${row.field_decks}`, "counted", `${row.players} players, ${row.evidence} evidence`)),
        h("p", {}, "Win difference matching vs rest: ", win && win.value !== null ? figure(`${signed(win.value * 100)} percentage points`, "estimate", "", interval(win.low, win.high, v => `${signed(v * 100)} points`)) : na((win && win.reason) || "not available")),
        h("p", {}, "Conversion-score difference matching vs rest: ", cut && cut.value !== null ? figure(`${signed(cut.value)} score points`, "estimate") : na((cut && cut.reason) || "not available")),
        h("p", {}, "Steps: ", Array.isArray(row.steps) ? (row.steps.join(" ") || "n/a (none listed)") : (row.steps || "n/a (none listed)")),
        h("p", {}, "Prerequisites: ", Array.isArray(row.prerequisites) ? (row.prerequisites.join(" ") || "n/a (none listed)") : (row.prerequisites || "n/a (none listed)")),
        h("p", { class: "muted" }, "Source: Commander Spellbook. Prevalence is counted; differences are estimates, associated with the line, not a matchup forecast."),
        row.templates && row.templates.length ? h("p", { class: "note" }, `Templates, not tracked as named cards: ${row.templates.join(", ")}`) : "",
        row.untracked && row.untracked.length ? h("p", { class: "note" }, `Untracked basics: ${row.untracked.join(", ")}`) : "",
        row.note ? h("p", { class: "note" }, row.note) : "",
        h("p", {}, h("a", { href: packageHref(row.cards) }, "Analyze as package")));
    };
    const rows = c.rows.map(detail);
    out.append(...rows.slice(0, 15));
    if (rows.length > 15) out.append(h("details", {}, h("summary", {}, `Show the other ${rows.length - 15} played combos`), ...rows.slice(15)));
    return out;
  }

  function sharedPanel(shared) {
    const out = h("div", {}, h("h2", {}, "Shared combos"));
    if (!shared.length) return h("div", {}, h("h2", {}, "Shared combos"), h("p", {}, na("no combo is played by two or more commanders of the pod")));
    out.append(table(null, ["Combo", "Played by"], shared.map(s => [h("span", {}, s.cards.join(" + "), " ", h("a", { href: s.spellbook_url, target: "_blank", rel: "noopener" }, "Spellbook")),
      h("ul", { class: "plain" }, s.commanders.map(c => h("li", {}, `${c.commander}: ${c.matching_decks} of ${c.field_decks} decks`, c.play_rate === null ? "" : ` (${pct(c.play_rate)}, counted)`)))])));
    return out;
  }

  /* ------------------------------------------------------------ compare */

  App.screens.compare = async (args, query) => {
    const listing = await get("/api/decks");
    const options = selected => [h("option", { value: "" }, "choose a saved deck"), ...listing.decks.map(d => h("option", { value: d.id, selected: selected && !selected.startsWith("preview:") ? selected === d.id : false }, App.deckOptionLabel(d, listing.decks)))];

    /* One slot: a saved deck, or a link or pasted list (which becomes a read-only preview). */
    function slot(which, ref, version) {
      const fromPreview = ref && ref.startsWith("preview:");
      const saved = h("select", { id: `c-${which}`, name: which }, options(fromPreview ? "" : ref));
      const text = h("textarea", { id: `c-${which}-text`, name: `${which}-text`, rows: 4,
        "aria-label": `Or a link or pasted list for the ${which === "first" ? "first" : "second"} deck`,
        placeholder: "a Moxfield, Archidekt or EDHTop16 link, or the list pasted as text" });
      const note = fromPreview
        ? h("p", { class: "muted", id: `c-${which}-preview` }, "Using an unsaved preview.")
        : version ? h("p", { class: "muted", id: `c-${which}-version` }, `Using saved version ${version}.`) : "";
      return { saved, text, ref, version, note };
    }
    const first = slot("first", query.get("first"), query.get("first_version"));
    const second = slot("second", query.get("second"), query.get("second_version"));

    const form = h("form", { id: "compare-form" }, h("div", { class: "cols" },
      h("div", { class: "card" }, h("h3", {}, "First deck"), first.note, h("label", {}, "A saved deck", first.saved),
        h("label", {}, "or a link / pasted list", first.text)),
      h("div", { class: "card" }, h("h3", {}, "Second deck"), second.note, h("label", {}, "A saved deck", second.saved),
        h("label", {}, "or a link / pasted list", second.text))),
      h("div", { class: "row" }, h("button", { type: "submit", class: "btn primary" }, "Compare")),
      h("p", { class: "muted" }, "A deck that is not saved shows as a read-only preview here; you can save it as your deck from the comparison."));
    const message = h("div", { id: "compare-message", "aria-live": "polite" });

    async function refOf(slot) {
      const text = slot.text.value.trim();
      if (text) {
        const preview = await post("/api/decks/preview", { source: text });
        sessionStorage.setItem(`cedh.preview.${preview.token}`, JSON.stringify(preview));
        return `preview:${preview.token}`;
      }
      if (slot.saved.value) return slot.saved.value;
      if (slot.ref && slot.ref.startsWith("preview:")) return slot.ref;
      return "";
    }

    form.onsubmit = async event => {
      event.preventDefault();
      message.replaceChildren();
      try {
        const firstRef = await refOf(first), secondRef = await refOf(second);
        if (!firstRef || !secondRef) {
          message.replaceChildren(errorBox({ error: "Choose two decks", detail: "each side needs a saved deck, or a link or pasted list" }));
          return;
        }
        const q = new URLSearchParams({ first: firstRef, second: secondRef });
        if (firstRef === query.get("first") && query.get("first_version")) q.set("first_version", query.get("first_version"));
        if (secondRef === query.get("second") && query.get("second_version")) q.set("second_version", query.get("second_version"));
        location.hash = `#/compare?${q}`;
        if (location.hash === `#/compare?${q}`) App.route();
      } catch (error) { message.replaceChildren(errorBox(error)); }
    };

    const result = h("div", { id: "compare-result" });
    if (query.get("first") && query.get("second")) {
      try {
        const q = new URLSearchParams({ first: query.get("first"), second: query.get("second") });
        if (query.get("first_version")) q.set("first_version", query.get("first_version"));
        if (query.get("second_version")) q.set("second_version", query.get("second_version"));
        const report = await get(`/api/analysis/compare?${q}&${App.filterQuery()}`);
        App.setProvenance(report.provenance);
        result.append(compareReport(report, query.get("first"), query.get("second")));
      } catch (error) { result.append(errorBox(error)); }
    }
    return h("div", {}, h("h1", { class: "page-title" }, "Compare two decks"),
      h("p", { class: "page-sub" }, "Either deck can be a saved deck, a link, or a list pasted as text."),
      form, message, result);
  };

  function compareReport(r, firstRef, secondRef) {
    const out = h("div", {});
    out.append(h("p", { class: "readonly", id: "compare-readonly" }, "Comparison view: nothing here can be edited."));
    const copyButton = (ref, which) => {
      const body = ref.startsWith("preview:") ? { token: ref.slice(8) } : { deck_id: ref };
      const name = h("input", { type: "text", value: `${which === "first" ? r.first.label : r.second.label} copy`, "aria-label": "Name for the editable copy" });
      const form = h("form", { class: "row copy-form" }, name, h("button", { type: "submit" }, "Make an editable copy"));
      form.onsubmit = async event => {
        event.preventDefault();
        try {
          const saved = await post("/api/decks", { copy_of: body, name: name.value });
          App.flash = `Saved an editable copy as ${saved.deck_id}, version 1.`;
          location.hash = `#/deck/${enc(saved.deck_id)}`;
        } catch (error) { form.after(errorBox(error)); }
      };
      return form;
    };
    out.append(h("div", { class: "cols" },
      h("div", {}, h("h2", {}, `First: ${r.first.label}`), h("p", {}, `${plural(r.first.cards, "card")} (exact); field `, r.first.field_decks === null ? na(r.first.field_unavailable || "no field") : figure(`${r.first.field_decks} decks`, "counted")), copyButton(firstRef, "first")),
      h("div", {}, h("h2", {}, `Second: ${r.second.label}`), h("p", {}, `${plural(r.second.cards, "card")} (exact); field `, r.second.field_decks === null ? na(r.second.field_unavailable || "no field") : figure(`${r.second.field_decks} decks`, "counted")), copyButton(secondRef, "second"))));
    for (const side of [r.first, r.second]) if (side.unresolved.length) out.append(h("p", { class: "note" }, `${side.label}: no card data for ${side.unresolved.join(", ")}`));
    if (r.first.combos_unavailable || r.second.combos_unavailable) out.append(h("p", { class: "note" }, `Combos unavailable: ${[r.first.combos_unavailable, r.second.combos_unavailable].filter(Boolean).join("; ")}`));
    const rated = rows => new Map((rows || []).map(x => [x.name, x]));
    const ratings = [rated(r.field_ratings && r.field_ratings.first), rated(r.field_ratings && r.field_ratings.second)];
    const list = (title, diffs, which) => {
      const section = h("section", { class: "block" }, h("h3", {}, `${title} (${diffs.length})`));
      if (!diffs.length) { section.append(h("p", {}, na("none"))); return section; }
      const map = ratings[which];
      section.append(table(null, ["Card", "Copies first / second", "Play rate in its field", "Rating"], diffs.map(d => {
        const row = map.get(d.name);
        return [d.name, `${d.first} / ${d.second}`, row && row.play_rate !== null ? figure(pct(row.play_rate), "counted", `${row.decks_with} decks`) : na("no field figure"), row ? row.rating : na("not rated")];
      })));
      return section;
    };
    out.append(h("h2", {}, "Cards"), h("div", { class: "cols" }, list("Only in the first deck", r.cards.only_first, 0), list("Only in the second deck", r.cards.only_second, 1)),
      h("p", {}, `In both: ${r.cards.both.length} cards (exact). Basic lands: ${r.cards.basic_lands.first} against ${r.cards.basic_lands.second}.`));
    const a = r.composition.first, b = r.composition.second;
    out.append(h("h2", {}, "Composition"), table(null, ["", "First", "Second"], [
      ["Lands", String(a.lands), String(b.lands)], ["Nonland cards", String(a.nonlands), String(b.nonlands)],
      ["Average mana value of nonlands", a.average_mana_value === null ? na("no nonland cards") : a.average_mana_value.toFixed(2), b.average_mana_value === null ? na("no nonland cards") : b.average_mana_value.toFixed(2)],
      ...[...new Set([...Object.keys(a.types), ...Object.keys(b.types)])].sort().map(k => [k, String(a.types[k] || 0), String(b.types[k] || 0)])]));
    out.append(h("div", { class: "cols" }, Charts.curve(denseCurve(a), []), Charts.curve(denseCurve(b), [])));
    const tagLabel = key => (r.tags.first.labels && r.tags.first.labels[key]) || ({ counterspell: "Counterspells", removal: "Removal", ramp: "Ramp", draw: "Card draw", free: "Free spells", free_always: "Free spells (always)", free_conditional: "Free spells (conditional)" }[key] || key.replaceAll("_", " "));
    out.append(h("h2", {}, "Categories"), table(null, ["", "First", "Second"], Object.keys(r.tags.first.counts).map(k => [tagLabel(k), String(r.tags.first.counts[k]), String(r.tags.second.counts[k])])));
    out.append(h("h2", {}, "Combos"));
    if (!r.combos) out.append(h("p", {}, na("combos are unavailable for at least one deck")));
    else {
      const comboList = (title, items) => h("section", { class: "block" }, h("h3", {}, `${title} (${items.length})`),
        items.length ? h("ul", { class: "plain" }, items.map(c => h("li", {}, c.cards.join(" + "), c.templates.length ? ` + ${c.templates.join(", ")}` : "", h("div", { class: "muted" }, c.produces.join("; "))))) : h("p", {}, na("none")));
      out.append(h("div", { class: "cols" }, comboList("Only in the first deck", r.combos.only_first), comboList("Only in the second deck", r.combos.only_second)), comboList("In both decks", r.combos.both));
    }
    out.append(h("p", { class: "muted" }, r.credits.join(". ")));
    return out;
  }

  function denseCurve(comp) {
    const out = {};
    for (let i = 0; i <= comp.curve_overflow_from; i++) out[i] = comp.curve[String(i)] || 0;
    return out;
  }

  /* ------------------------------------------------------------ meta */

  App.screens.meta = async (args, query) => {
    const commander = args[0] ? decodeURIComponent(args[0]) : query.get("commander");
    if (commander) return metaCommander(commander, query);
    const q = query.get("q") || "";
    const sort = query.get("sort") || "share";
    const offset = Number(query.get("offset") || 0);
    const search = h("input", { type: "text", id: "meta-q", value: q, "aria-label": "Commander or partner pair" });
    const sortSelect = h("select", { id: "meta-sort", "aria-label": "Sort commanders" },
      ["share", "decks", "win", "conversion", "name"].map(value => h("option", { value, selected: sort === value }, value)));
    const form = h("form", { id: "meta-form" }, h("div", { class: "row" },
      h("label", {}, "Commander or pair", search), h("label", {}, "Sort", sortSelect),
      h("button", { type: "submit", class: "primary" }, "Browse")));
    form.onsubmit = event => {
      event.preventDefault();
      const next = new URLSearchParams();
      if (search.value.trim()) next.set("q", search.value.trim());
      next.set("sort", sortSelect.value);
      location.hash = `#/meta?${next}`;
    };
    const report = await get(`/api/analysis/meta?q=${enc(q)}&sort=${enc(sort)}&offset=${offset}&${App.filterQuery()}`);
    App.setProvenance(report.provenance);
    const rows = report.rows.map(row => [
      h("a", { href: `#/meta/${enc(row.commander)}` }, row.commander),
      row.share === null ? na("no named entries") : figure(pct(row.share), "counted", `${row.participation} named ${row.participation === 1 ? "entry" : "entries"}`),
      figure(String(row.decks), "counted", "complete lists"),
      row.win === null ? na("no games") : figure(pct(row.win), "counted", `${row.games} games`),
      row.draw === null ? na("no games") : figure(pct(row.draw), "counted"),
      row.conversion === null ? na("no known cut") : figure(row.conversion.toFixed(0), "estimate"),
      `${row.coverage.complete_decks} of ${row.coverage.commander_entries} lists`,
    ]);
    const pager = h("p", { class: "row" },
      offset > 0 ? h("a", { href: `#/meta?q=${enc(q)}&sort=${enc(sort)}&offset=${Math.max(0, offset - report.limit)}` }, "Previous") : "",
      ` ${offset + 1}–${Math.min(report.total, offset + report.rows.length)} of ${report.total} `,
      offset + report.limit < report.total ? h("a", { href: `#/meta?q=${enc(q)}&sort=${enc(sort)}&offset=${offset + report.limit}` }, "Next") : "");
    return h("div", {}, h("h1", {}, "Meta"),
      h("p", { class: "muted" }, "Browse commanders without importing a deck. Shares use named entries; list figures use complete 100-card decks. Sample data is labeled in the bar."),
      form, pager, h("div", { class: "tablewrap" }, table(null, ["Commander", "Meta share", "Complete lists", "Win rate", "Draw rate", "Conv. score", "List coverage"], rows)));
  };

  async function metaCommander(label, query) {
    const latest = query.get("latest_per_pilot") === "1";
    const place = query.get("place_max");
    const params = new URLSearchParams({ commander: label });
    if (latest) params.set("latest_per_pilot", "1");
    if (place) params.set("place_max", place);
    const report = await get(`/api/analysis/meta/commander?${params}&${App.filterQuery()}`);
    App.setProvenance(report.provenance);
    const search = h("input", { type: "search", id: "meta-card-q", "aria-label": "Search cards in this field" });
    const cardRows = () => report.cards.filter(card => !search.value.trim() || card.name.toLowerCase().includes(search.value.trim().toLowerCase())).slice(0, 50).map(card => [
      card.name, figure(`${card.decks} of ${report.decks}`, "counted"), card.band,
      card.cut_lift.value === null ? na(card.cut_lift.reason.replace(/^n\/a \(|\)$/g, "") || "missing or zero baseline") : figure(card.cut_lift.value.toFixed(2), "counted", `P(card|cut) ${card.cut_lift.card_given_cut}, P(card|miss) ${card.cut_lift.card_given_miss}`),
    ]);
    const cardsBox = h("div", { id: "meta-cards", class: "tablewrap" }, table(null, ["Card", "Inclusion", "Band", "Cut lift"], cardRows()));
    search.oninput = () => cardsBox.replaceChildren(table(null, ["Card", "Inclusion", "Band", "Cut lift"], cardRows()));
    const selected = query.getAll("ref");
    const listRows = report.lists.map(item => {
      const key = `${item.tid}:${item.player_id}`;
      const checked = selected.includes(key);
      return [
        item.player || na("unknown player"),
        item.tournament,
        item.place === undefined ? "" : String(item.place ?? ""),
        h("button", { type: "button", class: "btn small", onclick: () => {
          const next = new URLSearchParams(query);
          const refs = new Set(next.getAll("ref"));
          if (refs.has(key)) refs.delete(key); else if (refs.size < 3) refs.add(key);
          next.delete("ref");
          refs.forEach(value => next.append("ref", value));
          location.hash = `#/meta/${enc(label)}?${next}`;
        } }, checked ? "Selected" : "Select"),
        h("a", { href: `#/package?commander=${enc(label)}` }, "Open"),
      ];
    });
    const overlap = selected.length ? `${selected.length} of ${Math.min(3, report.lists.length)} selected` : "no reference selected";
    return h("div", {},
      h("p", {}, h("a", { href: "#/meta" }, "All commanders")),
      h("h1", {}, report.commander),
      h("p", { class: "muted" }, `Bands: staple ${report.bands.staple}, flex ${report.bands.flex}, fringe ${report.bands.fringe}. Clustering still excludes staples at ${report.bands.cluster_staple_exclusion}. Cut lift is P(card | cut) / P(card | missed cut), not P(cut | card).`),
      h("p", {}, latest ? "Latest list per pilot." : "Entry-weighted default.", " ",
        h("a", { href: `#/meta/${enc(label)}?latest_per_pilot=${latest ? "0" : "1"}` }, latest ? "Use every entry" : "Latest list per pilot")),
      report.unknown_ids ? h("p", { class: "note" }, `${report.unknown_ids} lists have an unknown player id.`) : "",
      report.place_available ? h("p", {}, "Recorded place is available for this field.") : h("p", { class: "note" }, "Recorded place filter is n/a (place not stored on this snapshot)."),
      h("h2", {}, "Builds"),
      report.builds.length ? h("div", { class: "tablewrap" }, table(null, ["Build", "Decks", "Share", "Defining cards"], report.builds.map(build => [build.label, String(build.decks), pct(build.share), build.defining_cards.join(", ")]))) : h("p", {}, na("no builds")),
      h("h2", {}, "Cards"), search, cardsBox,
      h("h2", {}, "Reference lists"),
      h("p", { id: "meta-overlap" }, `Overlap: ${overlap}. Field inclusion stays the full field total.`),
      h("div", { class: "tablewrap" }, table(null, ["Player", "Tournament", "Place", "", ""], listRows)));
  }

  App.screens.draft = async (args, query) => {
    const commander = query.get("commander") || "";
    const build = query.get("build") || "";
    const locks = query.get("lock") || "";
    const floors = query.get("role_floors") || "";
    const commanderInput = h("input", { type: "text", id: "draft-commander", value: commander, "aria-label": "Commander or partner pair" });
    const buildInput = h("input", { type: "text", id: "draft-build", value: build, "aria-label": "Build label" });
    const lockInput = h("input", { type: "text", id: "draft-locks", value: locks, "aria-label": "Locked cards, comma separated" });
    const floorInput = h("input", { type: "text", id: "draft-floors", value: floors, "aria-label": "Role floors, such as ramp:8" });
    const form = h("form", { id: "draft-form" }, h("div", { class: "row" },
      h("label", {}, "Commander", commanderInput), h("label", {}, "Build", buildInput),
      h("label", {}, "Locks", lockInput), h("label", {}, "Role floors", floorInput),
      h("button", { type: "submit", class: "primary" }, "Generate draft")));
    form.onsubmit = event => {
      event.preventDefault();
      const next = new URLSearchParams();
      if (commanderInput.value.trim()) next.set("commander", commanderInput.value.trim());
      if (buildInput.value.trim()) next.set("build", buildInput.value.trim());
      lockInput.value.split(",").map(name => name.trim()).filter(Boolean).forEach(name => next.append("lock", name));
      if (floorInput.value.trim()) next.set("role_floors", floorInput.value.trim());
      location.hash = `#/draft?${next}`;
    };
    const body = [h("h1", {}, "Build draft"), h("p", { class: "muted" }, "Starts from one observed complete list of a chosen build. Cards are never invented. If locks or role floors cannot be met, the draft abstains."), form];
    if (!commander) return h("div", {}, body);
    const params = new URLSearchParams({ commander });
    if (build) params.set("build", build);
    query.getAll("lock").forEach(name => params.append("lock", name));
    if (floors) params.set("role_floors", floors);
    const report = await get(`/api/analysis/draft?${params}&${App.filterQuery()}`);
    App.setProvenance(report.provenance);
    if (report.abstain) {
      body.push(h("p", { id: "draft-abstain" }, na((report.reason || "abstained").replace(/^n\/a \(|\)$/g, ""))));
      return h("div", {}, body);
    }
    body.push(h("p", { id: "draft-summary", class: "metric-line" }, `${report.card_count} cards including ${report.commander} from ${report.representative.tournament}. Build ${report.build}.`),
      h("p", { class: "muted" }, report.note));
    body.push(h("div", { class: "tablewrap" }, table(null, ["Card", "Qty", "Origin", "Field", "Build", "Players", "Alternatives"],
      report.slots.map(slot => [
        slot.name, String(slot.quantity), slot.origin,
        slot.field_inclusion === null ? na("no lists") : figure(pct(slot.field_inclusion), "counted"),
        slot.build_inclusion === null ? na("no build lists") : figure(pct(slot.build_inclusion), "counted"),
        String(slot.players), (slot.alternatives || []).join(", ") || "—",
      ]))));
    const held = report.held_out;
    body.push(h("h2", {}, "Held-out package coverage"),
      h("p", { class: "metric-line" }, "Draft ", held.draft.jaccard === undefined ? na(held.draft.reason || "no held-out lists") : figure(held.draft.jaccard.toFixed(2), "counted", `${held.draft.held_out_lists} lists`),
        " · popularity baseline ", held.popularity.jaccard === undefined ? na(held.popularity.reason || "no held-out lists") : figure(held.popularity.jaccard.toFixed(2), "counted")),
      h("p", { class: "muted" }, held.note));
    if (report.unresolved && report.unresolved.length) body.push(h("p", { class: "note" }, `Unresolved evidence: ${report.unresolved.join(", ")}`));
    const altParams = new URLSearchParams({ commander });
    if (build) altParams.set("build", build);
    const alternatives = await get(`/api/analysis/alternatives?${altParams}&${App.filterQuery()}`);
    body.push(h("h2", {}, "Package alternatives"), h("p", { class: "muted" }, alternatives.note || alternatives.reason || ""));
    if (!alternatives.proposals.length) body.push(h("p", { id: "alt-empty" }, na((alternatives.reason || "no exclusive packages").replace(/^n\/a \(|\)$/g, ""))));
    alternatives.proposals.forEach((proposal, index) => {
      const box = h("section", { class: "block", id: `alt-${index}` },
        h("h3", {}, `Swap ${proposal.remove.join(", ")} for ${proposal.add.join(", ")}`),
        proposal.supported ? h("p", {}, `Players ${proposal.left.players} vs ${proposal.right.players}. Pilot overlap ${proposal.pilot_overlap}.`) : h("p", {}, na((proposal.reason || "unsupported").replace(/^n\/a \(|\)$/g, ""))),
        proposal.win_difference && proposal.win_difference.raw !== null && proposal.win_difference.raw !== undefined
          ? h("p", { class: "metric-line" }, "Win difference raw ", figure(pts(proposal.win_difference.raw), "estimate", proposal.win_difference.sample),
            " · shrunk ", proposal.win_difference.shrunk === null || proposal.win_difference.shrunk === undefined ? na((proposal.win_difference.reason || "not shrunk").replace(/^n\/a \(|\)$/g, "")) : figure(pts(proposal.win_difference.shrunk), "estimate"))
          : "",
        proposal.latest_per_pilot && proposal.latest_per_pilot.sign_reversal ? h("p", { class: "note" }, "Sign reversal under latest-list-per-pilot weighting.") : "",
        proposal.preview ? h("p", {}, "Preview stays one unit and does not save. Revert restores the draft.") : "");
      body.push(box);
    });
    return h("div", { id: "draft-result" }, body);
  };

  App.screens.replay = async (args, query) => {
    const commander = query.get("commander") || "";
    const pod = query.get("pod") || "";
    const commanderInput = h("input", { type: "text", id: "replay-commander", value: commander, "aria-label": "Commander or partner pair" });
    const podInput = h("input", { type: "text", id: "replay-pod", value: pod, "aria-label": "Pod commanders, separated by |" });
    const form = h("form", { id: "replay-form" }, h("div", { class: "row" },
      h("label", {}, "Commander", commanderInput), h("label", {}, "Pod overlay", podInput),
      h("button", { type: "submit", class: "primary" }, "Replay field")));
    form.onsubmit = event => {
      event.preventDefault();
      const next = new URLSearchParams();
      if (commanderInput.value.trim()) next.set("commander", commanderInput.value.trim());
      podInput.value.split("|").map(name => name.trim()).filter(Boolean).forEach(name => next.append("pod", name));
      location.hash = `#/replay?${next}`;
    };
    const body = [h("h1", {}, "Field replay"), h("p", { class: "muted" }, "Freeze a draft before a cutoff, then score later events. Pod overlay stays separate from observed prevalence. This is not a matchup forecast."), form];
    if (!commander) return h("div", {}, body);
    const params = new URLSearchParams({ commander });
    query.getAll("pod").forEach(name => params.append("pod", name));
    const report = await get(`/api/analysis/replay?${params}&${App.filterQuery()}`);
    App.setProvenance(report.provenance);
    if (report.abstain) {
      body.push(h("p", {}, na((report.reason || "abstained").replace(/^n\/a \(|\)$/g, ""))));
      return h("div", {}, body);
    }
    body.push(h("p", { id: "replay-recommendation" }, report.recommendation), h("p", { class: "muted" }, report.note));
    body.push(h("div", { class: "tablewrap" }, table(null, ["Cutoff", "Later lists", "Draft error", "Last list", "Popularity", "Abstain"],
      report.windows.map(window => [
        window.cutoff_day || App.dayFromUnix(window.cutoff), String(window.later_lists),
        window.draft.inclusion_error === null ? na(window.draft.reason || "no score") : figure(window.draft.inclusion_error.toFixed(2), "counted"),
        window.last_list.inclusion_error === null ? na(window.last_list.reason || "no score") : figure(window.last_list.inclusion_error.toFixed(2), "counted"),
        window.popularity.inclusion_error === null ? na(window.popularity.reason || "no score") : figure(window.popularity.inclusion_error.toFixed(2), "counted"),
        window.abstain ? "yes" : "no",
      ]))));
    if (report.pod_overlay) {
      body.push(h("h2", {}, "Pod overlay"), h("p", { class: "muted" }, "Observed prevalence is listed separately. No matchup odds."),
        h("div", { class: "tablewrap" }, table(null, ["Commander", "Observed entries"], report.pod_overlay.map(row => [row.commander, String(row.observed_entries)]))));
    }
    if (report.answers) {
      body.push(h("h2", {}, "Plausible answers"), h("p", {}, report.answers.reason ? na(report.answers.reason.replace(/^n\/a \(|\)$/g, "")) : `${report.answers.count} tagged interaction cards`, h("span", { class: "muted" }, ` ${report.answers.reading}`)));
    }
    const save = h("button", { type: "button", id: "replay-save" }, "Save evidence record");
    const saved = h("p", { id: "replay-saved" });
    save.onclick = async () => {
      const result = await post("/api/analysis/replay", { commander, pod: query.getAll("pod"), save: true });
      saved.replaceChildren(`Saved ${result.evidence.path}`);
    };
    body.push(save, saved);
    return h("div", { id: "replay-result" }, body);
  };

  App.screens.threats = App.screens.threat;
  App.screens.missing = async () => h("div", {}, h("h1", {}, "Nothing here"), h("p", {}, h("a", { href: "#/" }, "Back to the decks")));
  App.boot();
})();
