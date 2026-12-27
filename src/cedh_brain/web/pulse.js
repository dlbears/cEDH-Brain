"use strict";
/* Pulse: commander timeline, optional saved-deck report, cited questions, inbox. Opening this screen does not poll a feed. */
(() => {
  const { h, get, post, errorBox } = App;
  let pollTimer = null;
  let lastRevision = null;

  function stopPoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPoll(refresh) {
    stopPoll();
    pollTimer = setInterval(async () => {
      if (!location.hash.startsWith("#/pulse")) {
        stopPoll();
        return;
      }
      try {
        const health = await get("/api/pulse/health");
        if (lastRevision && health.revision !== lastRevision) refresh();
        lastRevision = health.revision;
      } catch (error) { /* the next tick retries */ }
    }, 4000);
  }

  function leadList(digest) {
    if (!digest || !digest.commanders || !digest.commanders.length) return h("p", { class: "muted" }, "No digest yet.");
    return h("div", {}, digest.commanders.map(block => h("section", { class: "block" },
      h("h3", {}, block.commander_key),
      h("ul", { class: "plain" }, (block.leads || []).map(lead => h("li", {}, `${lead.title} · cutoff ${lead.source_cutoff_et || "n/a"} · discovered ${lead.discovered_at_et || "n/a"}`))))));
  }

  function formatFit(value) {
    if (value === null || value === undefined || value === "") return "n/a";
    const number = Number(value);
    if (!Number.isFinite(number)) return "n/a";
    return `${Math.round(number * 100)}%`;
  }

  function cleanVariant(label) {
    if (!label) return "n/a";
    const text = String(label);
    const match = text.match(/^(.*) \(([^)\s]+)\)$/);
    return match ? match[1] : text;
  }

  function threatNames(items, ownCommander) {
    return (items || [])
      .map(item => (item && (item.commander || item.card)) || "")
      .filter(name => name && name !== ownCommander);
  }

  function nameList(names) {
    if (!names.length) return h("p", {}, "none");
    return h("ul", { class: "plain" }, names.map(name => h("li", {}, name)));
  }

  function pulseDeckLabels(decks) {
    const labels = (decks || []).map(deck => {
      const name = deck.name || deck.id;
      const commanders = deck.commanders || "";
      const bits = [name];
      if (commanders && commanders !== name) bits.push(commanders);
      if (deck.latest_version !== null && deck.latest_version !== undefined) bits.push(`v${deck.latest_version}`);
      return bits.join(" · ");
    });
    const counts = {};
    for (const label of labels) counts[label] = (counts[label] || 0) + 1;
    return (decks || []).map((deck, index) => counts[labels[index]] > 1 ? `${labels[index]} · ${deck.id}` : labels[index]);
  }

  function commanderForDeck(deck, data) {
    if (!deck) return "";
    const wanted = deck.commanders || "";
    const watches = data.watches || [];
    const timelines = data.timelines || [];
    const hit = watches.find(item => item.commander_key === wanted) || timelines.find(item => item.watch.commander_key === wanted);
    return hit ? (hit.commander_key || hit.watch.commander_key) : "";
  }

  function reportView(report, deck) {
    if (!report) return "";
    const tests = (report.reversible_tests || []).map(item => item.note || "preview only");
    const titleBits = ["Saved-deck report"];
    const deckName = report.deck_name || (deck && deck.name);
    if (deckName) titleBits.push(deckName);
    if (report.version !== null && report.version !== undefined) titleBits.push(`v${report.version}`);
    if (report.commander_key) titleBits.push(report.commander_key);
    const own = report.commander_key || (deck && deck.commanders) || "";
    return h("section", { class: "card", id: "pulse-report" },
      h("h2", {}, titleBits.join(" · ")),
      h("p", {}, `Nearest variant: ${cleanVariant(report.nearest_variant)}`),
      h("h3", {}, "Standard inclusions missing"),
      h("p", {}, (report.standard_inclusions_missing || report.missing_core || []).join(", ") || "none"),
      h("h3", {}, "Unusual slots"),
      h("p", {}, (report.unusual_slots || report.unusual || []).join(", ") || "none"),
      h("h3", {}, "Package fit"),
      h("p", { id: "pulse-package-fit" }, formatFit(report.package_fit)),
      h("h3", {}, "New threats"),
      nameList(threatNames(report.new_threats, own)),
      h("h3", {}, "Lines gained / lost"),
      h("p", {}, `gained ${(report.lines_gained || []).join(", ") || "none"}; lost ${(report.lines_lost || []).join(", ") || "none"}`),
      h("h3", {}, "Reversible tests"),
      h("p", {}, tests.join("; ") || "none"));
  }

  function timelineView(data, query) {
    const decks = data.decks || [];
    const labels = pulseDeckLabels(decks);
    const selectedDeck = decks.find(item => item.id === query.get("deck")) || null;
    const deckCommander = commanderForDeck(selectedDeck, data);
    const selected = deckCommander || query.get("commander") || ((data.timelines[0] || {}).watch || {}).commander_key || "";
    const current = data.timelines.find(item => item.watch.commander_key === selected) || data.timelines[0];
    const commanderSelect = h("select", { id: "pulse-commander", "aria-label": "Watched commander" },
      data.timelines.map(item => h("option", { value: item.watch.commander_key, selected: current && item.watch.commander_key === current.watch.commander_key },
        item.watch.nickname || item.watch.commander_key)));
    const deckSelect = h("select", { id: "pulse-deck", "aria-label": "Optional saved deck" },
      h("option", { value: "" }, "no saved deck"),
      decks.map((deck, index) => h("option", { value: deck.id, selected: query.get("deck") === deck.id }, labels[index])));
    const go = (commander, deckId) => {
      const params = new URLSearchParams();
      if (commander) params.set("commander", commander);
      if (deckId) params.set("deck", deckId);
      location.hash = params.toString() ? `#/pulse?${params}` : "#/pulse";
    };
    commanderSelect.onchange = () => { go(commanderSelect.value, deckSelect.value); };
    deckSelect.onchange = () => {
      const deck = decks.find(item => item.id === deckSelect.value);
      go(commanderForDeck(deck, data) || commanderSelect.value, deckSelect.value);
    };

    const pause = h("button", { type: "button", id: "pulse-pause" }, data.paused ? "Resume Pulse" : "Pause Pulse");
    pause.onclick = async () => {
      await post("/api/pulse/settings", { paused: !data.paused, enabled: true });
      App.route();
    };
    const notes = h("label", {}, h("input", { type: "checkbox", id: "pulse-notifications", checked: data.notifications }), " Local notifications");
    notes.querySelector("input").onchange = async event => {
      await post("/api/pulse/settings", { notifications: event.target.checked });
    };

    const profile = current ? current.profile : null;
    const movement = profile && profile.movement;
    const asOf = data.as_of_day || data.as_of_et || "n/a";
    const nextDue = data.next_due_day || data.next_due_et || "n/a";
    const status = h("p", { id: "pulse-status", "data-revision": data.revision || "" },
      `Results ${data.results_status}. Chat ${data.chat}. As of ${asOf}. Next due ${nextDue}.`);
    const body = [
      h("h1", { class: "page-title" }, "Pulse"),
      h("p", { class: "page-sub" }, "Commander timeline. Saved decks are optional. Chat stays off until a cleared corpus is present. Opening this screen does not poll a feed."),
      h("div", { class: "row", id: "pulse-controls" }, commanderSelect, deckSelect, pause, notes),
      status,
    ];
    if (data.paused) body.push(h("p", { class: "note", id: "pulse-paused" }, "Pulse is paused. Local deck tools stay available."));
    if (!data.timelines.length) {
      body.push(h("p", {}, "No watched commanders yet."));
    } else if (profile) {
      const facing = threatNames(profile.opponents, profile.commander_key);
      body.push(h("section", { class: "block", id: "pulse-timeline" },
        h("h2", {}, profile.nickname || profile.commander_key),
        h("p", {}, `${profile.named} named registrations, ${profile.complete} complete lists.`),
        movement ? h("p", { id: "pulse-movement" }, `${movement.card}: ${movement.previous.lists}/${movement.previous.of} → ${movement.recent.lists}/${movement.recent.of}`) : h("p", { class: "muted" }, "No highlighted movement in this view."),
        profile.pairs ? h("p", {}, `Pair collapse: ${profile.pairs.list_pair_matches} list-pair matches, ${profile.pairs.distinct_pairs} distinct pair.`) : "",
        h("h3", {}, "Unresolved tests"),
        h("ul", { class: "plain" }, (profile.unresolved || []).map(item => h("li", {}, item))),
        facing.length ? h("div", {}, h("h3", {}, "What you may face"), nameList(facing)) : ""));
      const report = (current.reports || []).find(item => !selectedDeck || item.deck_id === selectedDeck.id) || (current.reports || [])[0];
      if (report && (!selectedDeck || report.commander_key === selectedDeck.commanders || report.commander_key === current.watch.commander_key)) {
        body.push(reportView(report, selectedDeck));
      }
    }

    const question = h("input", { type: "text", id: "pulse-question", "aria-label": "Pulse question", placeholder: "How often did Kinnan run Basalt last month?" });
    const mode = h("select", { id: "pulse-mode", "aria-label": "Route override" },
      h("option", { value: "" }, "route automatically"),
      h("option", { value: "sql" }, "exact counts"),
      h("option", { value: "text" }, "cited text"),
      h("option", { value: "compare" }, "compare"),
      h("option", { value: "multihop" }, "multi-hop"));
    const ask = h("button", { type: "submit", class: "primary", id: "pulse-ask" }, "Ask");
    const answer = h("div", { id: "pulse-answer" });
    const form = h("form", { id: "pulse-query" }, h("div", { class: "row" }, question, mode, ask));
    form.onsubmit = async event => {
      event.preventDefault();
      const payload = { question: question.value, watch: commanderSelect.value, deck: deckSelect.value || undefined, as_of: data.as_of };
      if (mode.value) payload.mode = mode.value;
      answer.replaceChildren(h("p", { class: "muted", id: "pulse-asking" }, "Asking…"));
      try {
        const result = await post("/api/pulse/query", payload);
        const cites = (result.citations || []).map(item => item.span || item.message_id || item.kind || item.card || "").filter(Boolean);
        answer.replaceChildren(
          h("p", { id: "pulse-route" }, `Route: ${result.route}`),
          h("p", { id: "pulse-answer-text" }, result.answer),
          cites.length ? h("ul", { class: "plain", id: "pulse-citations" }, cites.map(text => h("li", {}, text))) : h("p", { class: "muted" }, "No citations."),
          (result.caveats || []).length ? h("p", { class: "muted" }, result.caveats.join("; ")) : "");
      } catch (error) {
        answer.replaceChildren(errorBox(error));
      }
    };
    body.push(h("section", { class: "block", id: "pulse-search" }, h("h2", {}, "Ask Pulse"), form, answer));

    body.push(h("section", { class: "block", id: "pulse-inbox" }, h("h2", {}, "Inbox"),
      (data.inbox || []).length ? h("ul", { class: "plain" }, data.inbox.map(item => h("li", {}, `${item.kind}: ${item.title}`))) : h("p", { class: "muted" }, "Inbox is empty.")));
    body.push(h("section", { class: "block", id: "pulse-digest" }, h("h2", {}, "Latest digest"), leadList(data.digest)));
    return h("div", { id: "pulse-screen" }, body);
  }

  App.screens.pulse = async (args, query, stillCurrent) => {
    const params = new URLSearchParams();
    if (query.get("deck")) params.set("deck", query.get("deck"));
    const path = params.toString() ? `/api/pulse?${params}` : "/api/pulse";
    const data = await get(path);
    if (stillCurrent && !stillCurrent()) return h("div");
    lastRevision = data.revision;
    startPoll(() => App.route());
    return timelineView(data, query);
  };

  App.boot();
})();
