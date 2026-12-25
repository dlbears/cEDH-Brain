"use strict";
/* Screens 4 and 5: edit a saved deck (with unsaved changes kept in this browser), its versions, and its suggestions. */
(() => {
  const { h, get, post, enc, na, figure, table, errorBox, plural } = App;
  const draftKey = (id, base) => `cedh.draft.${id}.${base}`;

  function otherDrafts(id, base) {
    const found = [];
    for (let i = 0; i < localStorage.length; i++) {
      const key = localStorage.key(i);
      const m = key && key.startsWith(`cedh.draft.${id}.`) ? Number(key.slice(`cedh.draft.${id}.`.length)) : null;
      if (m !== null && m !== base) found.push(m);
    }
    return found;
  }

  const changeText = change => [...change.added.map(c => `+ ${c.quantity > 1 ? c.quantity + " " : ""}${c.name}${c.board !== "main" && c.board !== "commander" ? ` (${c.board})` : ""}`),
    ...change.removed.map(c => `− ${c.quantity > 1 ? c.quantity + " " : ""}${c.name}${c.board !== "main" && c.board !== "commander" ? ` (${c.board})` : ""}`)].join(", ");

  /* ------------------------------------------------------------ edit */

  App.screens.edit = async (args, query, current) => {
    const id = args[0];
    const [detail, history] = await Promise.all([get(`/api/decks/${enc(id)}`), get(`/api/decks/${enc(id)}/versions`)]);
    const base = detail.version.number;
    const key = draftKey(id, base);
    let stored = null;
    try { stored = JSON.parse(localStorage.getItem(key)); } catch (error) { /* a damaged draft is ignored */ }
    const state = {
      deck: stored ? stored.deck : detail.version.deck,
      warnings: stored ? stored.warnings : detail.warnings,
      legal: stored ? stored.legal : detail.legal,
      unavailable: stored ? stored.unavailable : detail.warnings_unavailable,
      dirty: Boolean(stored),
      swapOut: null,
      hits: [],
    };
    const root = h("div", { class: "edit-screen" });
    const message = h("div", { id: "edit-message", "aria-live": "polite" });

    const persist = () => localStorage.setItem(key, JSON.stringify({ deck: state.deck, warnings: state.warnings, legal: state.legal, unavailable: state.unavailable }));

    async function edit(operation) {
      message.replaceChildren();
      try {
        const result = await post("/api/edit-preview", { deck: state.deck, operation });
        state.deck = result.deck; state.warnings = result.warnings; state.legal = result.legal; state.unavailable = null;
        state.dirty = true; state.swapOut = null; state.hits = [];
        persist();
        render();
      } catch (error) { message.replaceChildren(errorBox(error)); }
    }

    function render() {
      root.replaceChildren(
        h("h1", {}, `Edit ${detail.deck.name} `, h("span", { class: "muted" }, `from version ${base}`), state.dirty ? h("span", { class: "unsaved", id: "unsaved-mark" }, " unsaved changes") : ""),
        h("p", {}, h("a", { href: `#/deck/${enc(id)}` }, "Statistics of the saved deck"), " · ", h("a", { href: `#/suggestions/${enc(id)}` }, "Suggestions")),
        otherDrafts(id, base).length ? h("p", { class: "note" }, `There are unsaved changes made on older version ${otherDrafts(id, base).join(", ")}; they do not apply to version ${base}. `,
          h("button", { type: "button", onclick: () => { otherDrafts(id, base).forEach(b => localStorage.removeItem(draftKey(id, b))); render(); } }, "Discard them")) : "",
        message, warningsBlock(), searchBlock(), deckBlock(), trimBlock(), saveBlock(), versionsBlock());
    }

    function warningsBlock() {
      const out = h("section", { class: "block", id: "edit-legality" }, h("h2", {}, "Legality of this draft"));
      if (state.legal === null) out.append(h("p", { class: "note" }, `Legality is unknown: ${state.unavailable}`));
      else out.append(h("p", { id: "edit-legal-state", class: state.legal ? "ok" : "note" }, state.legal ? "No legality warnings." : `${plural(state.warnings.length, "warning")}. A draft may be saved with warnings and is labelled not legal.`));
      if (state.warnings && state.warnings.length) out.append(h("ul", { class: "plain warnlist", id: "edit-warnings" }, state.warnings.map(w => h("li", {}, w.card ? `${w.card}: ` : "", w.detail))));
      return out;
    }

    function searchBlock() {
      const input = h("input", { type: "search", id: "search", name: "q", autocomplete: "off", "aria-describedby": "search-help" });
      const results = h("ul", { class: "plain", id: "hits", "aria-label": "Matching cards" });
      const renderHits = () => results.replaceChildren(...state.hits.map(hit => h("li", { class: "hit" },
        h("button", { type: "button", class: "add-hit", onclick: () => pick(hit.name) }, state.swapOut ? `Swap in ${hit.name}` : `Add ${hit.name}`),
        h("span", { class: "rate" }, hit.play_rate === null ? "play rate n/a (no field figure)" : `${(hit.play_rate * 100).toFixed(1)}% of this commander's decks (counted)`))));
      const pick = name => (state.swapOut ? edit({ kind: "swap", out: state.swapOut, in: name }) : edit({ kind: "add", name }));
      let timer = null;
      const search = async () => {
        const q = input.value.trim();
        if (!q) { state.hits = []; renderHits(); return; }
        try {
          const found = await get(`/api/search?deck=${enc(id)}&q=${enc(q)}&${App.filterQuery()}`);
          if (input.value.trim() === q) { state.hits = found.hits; renderHits(); }
        } catch (error) { message.replaceChildren(errorBox(error)); }
      };
      input.oninput = () => { clearTimeout(timer); timer = setTimeout(search, 150); };
      const form = h("form", { id: "search-form", role: "search" },
        h("div", { class: "row" }, h("label", { for: "search" }, state.swapOut ? `Card to put in for ${state.swapOut}` : "Search a card to add"), input,
          h("button", { type: "button", id: "add-typed", onclick: () => input.value.trim() && pick(input.value.trim()) }, state.swapOut ? "Swap in the typed name" : "Add the typed name"),
          state.swapOut ? h("button", { type: "button", onclick: () => { state.swapOut = null; render(); } }, "Cancel the swap") : ""),
        h("p", { id: "search-help", class: "muted" }, "Suggestions come from card names already known on this computer, ordered by how many of this commander's decks play them; nothing is sent to a card site while you type."));
      form.onsubmit = event => { event.preventDefault(); search(); };
      renderHits();
      return h("section", { class: "block" }, h("h2", {}, "Add or swap"), form, results);
    }

    function deckBlock() {
      const out = h("section", { class: "block", id: "working-deck" }, h("h2", {}, "The deck"));
      out.append(h("h3", {}, "Commander"), h("ul", { class: "plain" }, state.deck.commanders.map(c => h("li", {}, `${c.quantity} ${c.name}`))));
      const boards = [["main", "Main deck", state.deck.cards], ...Object.entries(state.deck.extra_boards || {}).map(([b, e]) => [b, b, e])];
      for (const [board, title, entries] of boards) {
        out.append(h("h3", {}, `${title} (${entries.reduce((n, e) => n + e.quantity, 0)})`));
        out.append(entries.length ? table(null, ["Qty", "Card", "Actions"], entries.map(entry => [
          h("span", {}, h("input", { type: "number", min: 1, value: entry.quantity, "aria-label": `Copies of ${entry.name}`, class: "qty", onchange: e => edit({ kind: "set_quantity", name: entry.name, quantity: Number(e.target.value) }) })),
          entry.name,
          h("span", { class: "row" },
            h("button", { type: "button", class: "remove", "aria-label": `Remove ${entry.name}`, onclick: () => edit({ kind: "remove", name: entry.name }) }, "Remove"),
            h("button", { type: "button", "aria-label": `Swap ${entry.name} for another card`, onclick: () => { state.swapOut = entry.name; render(); document.getElementById("search").focus(); } }, "Swap…"),
            h("select", { "aria-label": `Move ${entry.name} to another board`, onchange: e => e.target.value && edit({ kind: "move_to_board", name: entry.name, board: e.target.value }) },
              h("option", { value: "" }, "Move to…"), ...["main", "Considering", "Maybeboard", "Sideboard"].filter(b => b !== board).map(b => h("option", { value: b }, b)))),
        ])) : h("p", { class: "muted" }, "Empty."));
      }
      return out;
    }

    function trimBlock() {
      const locked = h("textarea", { id: "trim-locked", rows: 3, "aria-label": "Cards and combo pieces to lock, one per line" });
      const floors = h("input", { type: "text", id: "trim-floors", placeholder: "ramp:8, interaction:10", "aria-label": "Role floors" });
      const result = h("div", { id: "trim-result" });
      const form = h("form", { id: "trim-form" },
        h("p", { class: "muted" }, "Preview a trim of a 101–150 card pool to 100. Locks and role floors are kept. Nothing is saved until you save a version."),
        h("label", {}, "Locked cards", locked), h("label", {}, "Role floors", floors),
        h("button", { type: "submit" }, "Preview trim"));
      form.onsubmit = async event => {
        event.preventDefault();
        const role_floors = {};
        floors.value.split(",").map(part => part.trim()).filter(Boolean).forEach(part => {
          const [role, value] = part.split(":");
          if (role && value) role_floors[role.trim()] = Number(value);
        });
        try {
          const preview = await post("/api/trim-preview", {
            deck: state.deck,
            locked: locked.value.split("\n").map(line => line.trim()).filter(Boolean),
            role_floors,
          });
          result.replaceChildren(
            h("p", {}, preview.reason ? preview.reason : `Preview removes ${preview.removed.join(", ") || "nothing"} and leaves ${preview.cards} cards.`),
            h("p", { class: "muted" }, "The saved deck is unchanged until you apply this draft and save a version."),
            preview.reason ? "" : h("button", { type: "button", id: "trim-apply", onclick: () => {
              state.deck = preview.deck; state.dirty = true; persist(); render();
            } }, "Use this preview as the unsaved draft"));
        } catch (error) { result.replaceChildren(errorBox(error)); }
      };
      return h("section", { class: "block" }, h("h2", {}, "Trim and swap tray"), form, result);
    }

    function saveBlock() {
      const note = h("input", { type: "text", id: "note", name: "note", required: true, placeholder: "what changed and why" });
      const form = h("form", { id: "save-form" }, h("div", { class: "row" }, h("label", { for: "note" }, "Change note"), note,
        h("button", { type: "submit", class: "primary", id: "save-version" }, "Save version"),
        h("button", { type: "button", id: "discard", disabled: !state.dirty, onclick: () => { localStorage.removeItem(key); App.route(); } }, "Discard unsaved changes")));
      form.onsubmit = async event => {
        event.preventDefault();
        try {
          const saved = await post(`/api/decks/${enc(id)}/versions`, { deck: state.deck, base_version: base, note: note.value });
          localStorage.removeItem(key);
          App.flash = `Saved version ${saved.number}${saved.legal === false ? " (not legal: " + plural(saved.warnings.length, "warning") + ")" : ""}.`;
          location.hash = `#/deck/${enc(id)}`;
        } catch (error) { message.replaceChildren(errorBox(error)); }
      };
      return h("section", { class: "block" }, h("h2", {}, "Save"), form);
    }

    function versionsBlock() {
      const latest = history.versions[history.versions.length - 1].number;
      const rows = [...history.versions].reverse().map(v => [
        `Version ${v.number}`, v.created_at.slice(0, 16).replace("T", " "), v.note, changeText(v.change) || na("no card changes"),
        v.legal === null ? na("unknown") : v.legal ? "legal" : "not legal",
        h("span", { class: "row" }, h("a", { href: `#/deck/${enc(id)}?version=${v.number}` }, "Open read-only"),
          v.number === latest ? h("span", { class: "muted" }, "latest") : h("button", { type: "button", class: "revert", disabled: state.dirty, title: state.dirty ? "Save or discard your unsaved changes first" : "", onclick: () => revert(v.number) }, "Return to this version")),
      ]);
      const out = h("section", { class: "block", id: "versions" }, h("h2", {}, "Versions"), h("p", { class: "muted" }, "Earlier versions are kept. Returning to one saves a new version with its cards; nothing is rewritten."), table(null, ["Version", "Saved", "Note", "Change", "Legality", ""], rows));
      for (const name of history.damaged) out.append(h("p", { class: "note" }, `Skipped damaged version file ${name}`));
      return out;
    }

    async function revert(number) {
      try {
        const saved = await post(`/api/decks/${enc(id)}/revert`, { to_version: number, base_version: base });
        App.flash = `Returned to version ${number} as new version ${saved.number}.`;
        App.route();
      } catch (error) { message.replaceChildren(errorBox(error)); }
    }

    render();
    return root;
  };

  /* ------------------------------------------------------------ suggestions */

  App.screens.suggestions = async args => {
    const id = args[0];
    const [detail, listing] = await Promise.all([get(`/api/decks/${enc(id)}`), get(`/api/decks/${enc(id)}/suggestions`)]);
    const latest = detail.version.number;
    const root = h("div", {});
    const message = h("div", { id: "suggestion-message", "aria-live": "polite" });

    async function apply(s) {
      try {
        const done = await post(`/api/decks/${enc(id)}/suggestions/${s.id}/apply`);
        App.flash = `Applied ${s.id} as version ${done.applied_version}.`;
        location.hash = `#/deck/${enc(id)}`;
      } catch (error) { App.flashError = error; App.route(); }
    }
    async function dismiss(s, note) {
      try { await post(`/api/decks/${enc(id)}/suggestions/${s.id}/dismiss`, { note: note || null }); App.flash = `Dismissed ${s.id}.`; App.route(); } catch (error) { message.replaceChildren(errorBox(error)); }
    }

    const card = s => {
      const change = s.card_out && s.card_in ? `${s.card_out} → ${s.card_in}` : s.card_out ? `cut ${s.card_out}` : `add ${s.card_in}`;
      const note = h("input", { type: "text", "aria-label": `Note for dismissing ${s.id}`, placeholder: "why not (optional)" });
      return h("li", { class: "suggestion", id: `suggestion-${s.id}` },
        h("div", {}, h("strong", {}, change), " ", h("span", { class: "badge" }, s.status)),
        h("div", {}, s.reason),
        h("div", { class: "muted" }, `${s.author}, ${App.ageText(s.created_at)}, made against version ${s.base_version}${s.base_version !== latest && s.status === "pending" ? ` (the deck is now at version ${latest})` : ""}`),
        s.status === "stale" ? h("div", { class: "note" }, `No longer applies: ${s.note}`) : "",
        s.status === "applied" ? h("div", { class: "ok" }, `Applied as version ${s.applied_version}`) : "",
        s.status === "dismissed" && s.note ? h("div", { class: "muted" }, `Dismissed: ${s.note}`) : "",
        s.status === "pending" ? h("div", { class: "row" }, h("button", { type: "button", class: "primary apply", onclick: () => apply(s) }, "Apply"), note, h("button", { type: "button", class: "dismiss", onclick: () => dismiss(s, note.value) }, "Dismiss")) : "");
    };

    const pending = listing.suggestions.filter(s => s.status === "pending");
    const others = listing.suggestions.filter(s => s.status !== "pending").reverse();
    const out = (items, empty) => (items.length ? h("ul", { class: "plain" }, items.map(card)) : h("p", { class: "muted" }, empty));

    const cardOut = h("input", { type: "text", id: "s-out", placeholder: "card to take out (optional)" });
    const cardIn = h("input", { type: "text", id: "s-in", placeholder: "card to put in (optional)" });
    const reason = h("input", { type: "text", id: "s-reason", required: true });
    const form = h("form", { id: "suggestion-form" }, h("div", { class: "row" },
      h("label", {}, "Take out", cardOut), h("label", {}, "Put in", cardIn), h("label", {}, "Reason", reason), h("button", { type: "submit" }, "Add a suggestion")));
    form.onsubmit = async event => {
      event.preventDefault();
      try {
        await post(`/api/decks/${enc(id)}/suggestions`, { base_version: latest, card_out: cardOut.value || null, card_in: cardIn.value || null, reason: reason.value, author: "owner" });
        App.route();
      } catch (error) { message.replaceChildren(errorBox(error)); }
    };

    root.append(h("h1", {}, `Suggestions for ${detail.deck.name}`),
      h("p", {}, h("a", { href: `#/deck/${enc(id)}` }, "Back to the deck"), ` · the deck is at version ${latest}. A suggestion never changes the deck until you apply it.`),
      message, h("h2", {}, `Pending (${pending.length})`), out(pending, "Nothing pending."),
      h("h2", {}, "Add a suggestion"), form,
      h("h2", {}, "Earlier"), out(others, "Nothing applied, dismissed or stale yet."));
    for (const name of listing.damaged) root.append(h("p", { class: "note" }, `Skipped damaged suggestion file ${name}`));
    return root;
  };
})();
