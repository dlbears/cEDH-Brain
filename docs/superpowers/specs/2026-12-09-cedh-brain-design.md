# cEDH brain: design

Status: approved in conversation, section by section, on 2026-12-09. Awaiting the owner's review of this written form.

Evidence behind the decisions: `docs/recon/2026-12-09-source-recon.md`.

## 1. Purpose

A local tool for competitive Commander (cEDH) that helps its owner build, plan and compare decks. The owner pastes a Moxfield, Archidekt or EDHTop16 link, or deck text, and gets deck statistics, a side-by-side comparison with another deck of the same commander, tournament data about the cards, and two conversational agents: a rules judge and a deck builder.

Success means the owner can load any of their decks by link, compare it with a top-cut list, edit it, and get rules answers that cite their sources, with every number labelled by where it came from.

## 2. Scope

In the first build:

- Deck import by link (Moxfield, Archidekt, EDHTop16) and by pasted text or file.
- Exact deck statistics, estimated deck characteristics, combo detection.
- Tournament statistics computed locally from TopDeck.gg data.
- Card ratings, four insight groups, and correlations within one commander.
- Two-deck comparison, including a mock primer for the other deck.
- An interactive local page with deck editing, version history and a pending-suggestion list.
- An omp skill with commands and visuals in the chat.
- A judge agent and a deck-builder agent.

Not in the first build:

- A general hand or game simulator. The existing Kinnan simulator stays deck-specific.
- A deck price total.
- Writing changes back to Moxfield or Archidekt.
- Agents that change the owner's deck on their own.
- A politics persona.
- Agent-driven editing from the page (a possible later addition).

## 3. Standing rules

- **Discretion.** Official, documented data sources first. Requests are sparse, read-only and at human volume, with a named client identifier and visible credit. No login-gated or quota-limited feature is exercised by automation. Site internals of cedh.io are not called.
- **One set of calculations.** The page, the chat visuals and the agents read results produced by the same library.
- **Library first.** The core is a Python library that runs without a server or a browser. The local server and the omp skill are thin layers over it.
- **Source isolation.** Each data source has one entry point, so a change on a site touches one part.
- **Exact or estimate.** Every number is labelled. Curve, colored pips against mana sources and card types are exact. Cards drawn over a game, combo speed, win conditions and play style are estimates, each with its reasons and confidence. Every field statistic shows its number of entries and top cuts and a small-sample warning.
- **Observation, not cause.** Ratings and correlations are labelled as observations and never presented as proof that a card caused a result.
- **Approval of changes.** The owner edits the deck. An agent's suggestion is pending until the owner applies or dismisses it.
- **No invented facts.** A rules answer cites its source. A field an importer cannot supply is stored as unknown.

## 4. Structure

```mermaid
flowchart LR
  S[Sites and APIs] --> I[Importers]
  I --> D[Deck store]
  D --> ST[Stats]
  T[TopDeck data] --> M[Field statistics]
  C[Card and combo data] --> ST
  ST --> X[Comparison]
  M --> X
  D --> L[Local server]
  ST --> L
  X --> L
  M --> L
  L --> P[Page]
  ST --> K[omp skill]
  X --> K
  M --> K
  K --> G[Judge and builder agents]
  G --> R[Suggestion store]
  R --> P
  P -->|edits| L
```

| Piece | Responsibility |
|---|---|
| Core library (`cedh_brain`) | Importers, card and combo data, tournament data, statistics, comparison. Callable without a server. |
| Local server | Serves the page and answers its requests. All calculations go through the library. |
| Page | Single HTML and JavaScript application, no framework. |
| omp skill | Chat commands for loading, statistics and comparison; shows the same results as chat visuals; routes questions to the agents. |
| Agents | Judge and builder personas that read saved decks, statistics, card data and rules files. |
| Deck store | Saved decks with version history. |
| Suggestion store | Pending suggestions shared by the chat and the page. |

Locations:

- Project folder: wherever the repository is checked out (`git rev-parse --show-toplevel`). The repository is hosted on GitHub; its main branch is `main`. (Updated 2026-12-13: the design first named one folder on the first author's machine and a local repository with no remote.)
- Runtime data (caches, snapshots, saved decks, suggestions): `data/` in the project folder, not committed.
- Secrets: `~/.config/cedh-brain/secrets.env`, outside the project, holding `TOPDECK_API_KEY`. (Added 2026-12-13: an environment variable of the same name is read first, for machines where a secrets file is not practical.)

## 5. Deck model

One format for every deck, whatever its source. It is richer than any importer; a field an importer cannot supply is null (unknown), never dropped or defaulted.

Per card:

- name
- quantity
- board (the group the card belongs to)
- printing and set (optional)
- tags (optional)

Per deck:

- source URL
- importer used
- commanders, in order (partners and backgrounds keep their order)
- extra boards as an optional map, for example a "considering" board
- import warnings
- version history

## 6. Data sources and importers

### Importers

| Importer | Route | Notes |
|---|---|---|
| Moxfield link | Commander Spellbook `GET /card-list-from-url?url=<deck>` | Verified. Returns card names and quantities only. |
| Archidekt link | Same route | Verified for one deck set to Unlisted. A Private deck is refused. |
| EDHTop16 link | The decklist page, read directly | Verified with a plain fetch. |
| Text or file | One card per line, in the formats Moxfield and Archidekt export | Extra groups, printings and tags are kept when the text supplies them. The export formats are tested during the build. |

### Card and combo data

- Oracle text, rulings, mana cost, color identity, legality and images from Scryfall.
- Combos from Commander Spellbook's documented API (`backend.commanderspellbook.com`).
- Both are saved in a local cache. Each entry records when it was retrieved and can be refreshed on request.
- Each site's terms are followed: sparse unauthenticated requests, a named client identifier, handling of rate limiting, and a credit in the page.

### Tournament data

- The TopDeck.gg API (`topdeck.gg/api/docs`) is the live source, because EDHTop16's interface is private and EDHTop16 takes its data from TopDeck.gg.
- Tournament records are downloaded into a local snapshot. The snapshot records its date range, its filters and its source.
- Saved EDHTop16 pages are used only as a cross-check of calculations made from TopDeck.gg data.
- All field statistics are computed locally from the raw tournament records.
- A credit to TopDeck.gg appears wherever those numbers are shown.

## 7. Statistics

### Exact, from the card list

- Mana curve.
- Colored pips against mana sources, per color.
- Card types.
- Opening-hand odds: chance of 0 to 3 lands in a starting hand, and chance of a keepable hand under a stated rule.
- Early color access: chance of a source of a given color in an opening hand or by a stated turn.

### Counted, with conditions shown

- Interaction: counterspells and removal, and how many need no mana. Zero-mana spells are split into always castable and castable under stated conditions (a commander in play, a card to exile, life, alternative costs).
- Ramp and card draw.

### Estimates, with reasons and confidence

- Combo speed and win conditions.
- Play style: a label such as fast combo, midrange, control or stax, decided from measurable deck properties, with the reasons shown.

### Field statistics, from the tournament snapshot

For each card and commander: entries, play rate, win rate, conversion rate (top cuts divided by entries), and a conversion score weighted by tournament size. Each shows its sample size and a small-sample warning. The formula for each states its denominator and how draws are counted.

### Card ratings (modelled on cedh.io)

For each card in a deck, compared with other tournament decks of the same commander:

- play rate;
- win-rate difference between decks that run it and decks that don't, shrunk toward the commander's average when few decks run it, with a likely range;
- top-cut difference;
- number of decks behind each number;
- rating: Strong, Average or Sub-optimal by a written rule, or "Not enough data" below a minimum sample.

Insight groups: High Performers, Hidden Gems, Consider Cutting, Popular Cards Missing.

### Correlations within one commander

- Cards that appear together more often than chance.
- Complete combos and how the decks running them placed.
- Groups of decks that share card sets (different builds of the same commander), with each group's record.

### Safeguard against false findings

- A minimum number of decks behind each association.
- Each association reported with its size and a likely range.
- The whole search is checked against false discoveries: a held-out share of tournaments must show the same result, or a false-discovery limit is applied.
- Wording is "associated with", never "causes".

### New measures for the first build

Opening-hand odds, early color access and the interaction counts. Combo redundancy, commander timing and answers to specific threats are candidates for later.

## 8. Comparison

Two decks of the same commander, side by side:

- shared cards and cards unique to each deck, by group;
- each statistic for both decks, with the difference;
- combos in both decks and in only one;
- mana sources and pips for both decks;
- field statistics for each deck's cards;
- correlations for each card's presence.

The second deck comes either from a link the owner pastes or from the top-cut lists for that commander.

### Mock primer for the other deck

- Calculated sections: statistics, card lists, combos and mana analysis.
- A narrative section written by the builder agent, labelled as a draft that may not reflect the deck's real play style.

Freshness: calculated sections regenerate immediately after an edit. Narrative sections are marked stale, with the deck version they were written for, until the owner asks for a rewrite. An edit never triggers agent rewriting.

## 9. Page

A bar on every screen shows the commander or commanders, the deck version, the tournament data behind the numbers (source, date range, filters) and a small-sample warning where it applies.

Screens:

1. Load a deck: paste a link or text, or open a saved deck.
2. One deck: cards by group, with statistics, ratings, insight groups and combos. Clicking a card shows its Oracle text, rating and usage.
3. Two decks side by side: the comparison of section 8.
4. Edit a deck: add a card by search, remove a card, return to an earlier version.
5. Pending suggestions: each shows the card out, the card in and the reason; the owner applies or dismisses it.

Editing rules:

- Only the owner's own deck is editable. A comparison deck is read-only until the owner makes an editable copy, which becomes one of the owner's saved decks.
- Each change is saved as a new version. Earlier versions are kept.
- Edits never change the original deck on Moxfield or Archidekt.

Legality is warned about, never blocked:

- Cards outside the commander's color identity.
- More copies than the card allows; basic lands are only the common case of cards that allow any number.
- Banned cards.
- A commander pairing that is not allowed.
- A total other than 100 cards, commander included.

Checks follow card data from Scryfall legality and Oracle text. A draft may be saved with warnings and is labelled not legal until they are fixed.

## 10. Skill and agents

### Skill

Chat commands:

- load a deck from a link or text;
- show statistics for one deck as tables;
- compare two decks as tables and simple diagrams;
- route a question to an agent.

Every answer cites the saved data it used.

### Judge agent

- Answers rules questions.
- Quotes the Oracle text or ruling, or the Comprehensive Rules rule number, that an answer rests on, with the date of the saved data it was checked against.
- Says when it cannot verify a claim, and never guesses a rule.

### Builder agent

- Suggests changes, explains card choices and writes the narrative part of the mock primer.
- Its suggestions are labelled as opinions.
- It never changes the owner's deck.

### Boundaries

- Rules answers and deck-building opinions are labelled differently.
- Nothing an agent writes overrides a legality warning or a combo result computed from source data.
- Each agent receives only the files it needs for the question.

### Pending suggestions

1. The builder proposes a swap in chat with its reason.
2. The swap appears in the pending list on the page.
3. The owner applies or dismisses it.
4. Applying it saves a new version of the owner's deck.

## 11. Verification

Automated tests never contact a site; they use saved copies of real responses. Live requests are made only at two planned points: the early tournament-data check and the final end-to-end run.

| Part | Check |
|---|---|
| Deck format and text importer | Saved sample files. |
| Legality warnings | Cards that allow any number of copies and other exceptions. |
| Link importers | Saved copies of real responses. |
| Exact statistics | Checked by hand against the owner's Kinnan list, including the blue pip and mana-source figures. |
| Field statistics | Reproduce a number from a saved EDHTop16 or cedh.io page for the same date range, within a difference set after the first comparison. |
| Judge | Hard cases from the Kinnan notes, each with its expected answer. |
| Ratings and correlations | Built with known test data, including a case where a lucky result must not pass. |
| Page | Playwright drives the page: add and remove a card, save a version, return to an earlier version, apply and dismiss a suggestion. |

Hard rules cases for the judge: Kinnan's flip versus a search and Opposition Agent; Delighted Halfling's mana and what it may pay for; summoning-sick Pili-Pala and noncreature copies; Veil of Summer; Urza's Saga chapter III.

End-to-end checks on the real system:

1. Paste a Moxfield link, an Archidekt link and an EDHTop16 link; each loads the full deck.
2. Load two decks of the same commander and compare them.
3. Edit the owner's deck, save it and return to an earlier version.
4. Apply one pending suggestion and dismiss another.
5. Reproduce one saved cedh.io number within the allowed difference.
6. Run the same question through the chat and the page; the numbers match.

Playwright has two separate jobs: occasional captures of public pages for layout reference, taken once and reused from a saved set; and tests of our own page. Neither uses private routes or logged-in automation.

## 12. Build order

Riskiest data first. Each step is finished and checked before the next.

1. Deck format and text importer.
2. Card data from Scryfall, then legality warnings.
3. Early check of tournament data: first use of the TopDeck.gg key. How many tournaments and decklists it returns; whether decklists are complete; whether asking only for "EDH" events yields competitive events; whether one number from a saved EDHTop16 or cedh.io page can be reproduced for the same date range. A failure here changes ratings, correlations and field statistics and is decided before those are built.
4. Link importers through Commander Spellbook, and the EDHTop16 importer.
5. Deck statistics, then combos.
6. Field statistics.
7. Card ratings, insight groups and correlations, with the safeguard against false findings.
8. Local server and page.
9. Skill commands and chat visuals.
10. Judge and builder agents, and the narrative part of the mock primer.

## 13. Development practice

- ub-mode (`.omp/skills/ub-mode/SKILL.md`) is followed throughout: first make it work, then make it right, then practice.
- The failing test is written before the code.
- Quality gates from crapper, dryer and mutator: every function under CRAP 10, duplication removed, tests checked by mutation testing. The tools are installed and checked at the start of the build; if a gate cannot run, that is reported, not skipped silently.
- Small local commits. Each says why, what changed, and how it was proven.
- The repository is hosted on GitHub (updated 2026-12-13; it began as a local repository with no remote). Runtime data and secrets stay on the owner's computer and are never pushed.
- The design may be improved during the build where good coding and testing practice calls for it.

## 14. Decisions taken during the build, not before

- Rating thresholds and the minimum sample for each rating: set after the first comparison with a saved cedh.io page.
- The allowed difference for a reproduced field statistic: set after the first comparison.
- Held-out check or false-discovery limit for correlations: chosen when step 7 is reached.
- Whether TopDeck.gg's "EDH" format yields competitive events: answered at step 3.
- Which fields survive a Moxfield or Archidekt text export: answered at step 1's export tests and step 4.

## 15. Approved requirements and implementation defaults

Approved by the owner and not to be changed without asking:

- Discreet use of external sites: documented sources, sparse read-only requests, no login-gated or quota-limited feature by automation, no calls to cedh.io internals.
- Import by Moxfield link, Archidekt link, EDHTop16 link and pasted text.
- One local Python library shared by the page, the chat skill and the agents.
- An interactive local page on which the owner edits the deck, plus visuals in the omp chat.
- Only the owner's deck is editable; a comparison deck is read-only until copied.
- Every agent suggestion stays pending until the owner applies or dismisses it.
- Two agents: judge and deck builder. No politics persona.
- Two-deck comparison, with the second deck from a pasted link or from top-cut lists, including a mock primer for the other deck.
- TopDeck.gg as the live tournament source with all field statistics computed locally; EDHTop16 as saved snapshots used only to cross-check.
- Card ratings (Strong, Average, Sub-optimal), four insight groups and correlations within one commander.
- Every number labelled exact or estimate, with sample sizes.
- Early live check of the tournament data before ratings and correlations are built.
- ub-mode as the development discipline.
- A local tool: runtime data and secrets stay on the owner's computer. (Updated 2026-12-13: the code is now hosted on GitHub; the approved design was a local repository with no remote.)

Implementation defaults, chosen by the builder and open to change when good practice calls for it:

- The page is plain HTML and JavaScript without a framework.
- How the local server is built.
- The storage layout under `data/`.
- Where secrets are kept, as long as it is outside the repository.
- The formulas' exact details (shrinking, minimum samples, thresholds), subject to section 14.
- How the false-finding check is carried out, subject to section 14.
- File and module names.
- The new measures chosen for the first build (opening-hand odds, early color access, interaction counts).
- The saved cedh.io page is kept on disk as a layout reference and not tracked by git.
