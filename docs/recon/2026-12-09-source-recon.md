# Source recon (2026-12-09)

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

Evidence only. Nothing here is built yet. All results are from this machine, on this date.

## Discretion rules (owner instruction: stay out of trouble)

- Official, documented APIs first. TopDeck.gg is the documented source for tournament data; Scryfall for cards; Commander Spellbook for combos and deck links.
- Unofficial routes (cedh.io internals) were looked at once to understand how its stats are built. They are not a dependency of the design and are not called again.
- No login-gated or quota-limited feature is exercised by automation. cedh.io deck analysis consumes the owner's monthly free quota and is left to the owner in their own browser.
- Requests stay at human browsing volume, read-only, with visible attribution in the UI.
- Each importer is labelled by the source it came from.

## Deck importers

| Importer | Route | Status |
|---|---|---|
| Text or file | Local file or pasted text | Not tested. No external dependency. |
| EDHTop16 | Decklist page is server-rendered and holds the commander and full decklist | Works with a plain fetch |
| Moxfield | Commander Spellbook `GET /card-list-from-url?url=<deck>` | Verified: returned `main` (99 entries) and `commanders` (1) for Moxfield deck `Mi4yPy0jFUGPx6pI5x3OVw`. No login, no browser |
| Archidekt | Commander Spellbook `GET /card-list-from-url?url=<deck>` | Verified for deck `28932326` with only "Unlisted" ticked. The deck page also loads with a plain fetch. |

### Commander Spellbook deck contract

From its OpenAPI schema: a deck is exactly `main` and `commanders`, each a list of `{card, quantity}`. Card names only: no set, printing, extra boards (for example a "considering" list), price or tags. Scryfall supplies the card details.

### Archidekt

Deck `28932326` ("cedh_artifact_kinnan_deck") was tested three ways:

| State | Request | Result |
|---|---|---|
| Private | Plain fetch of the deck page | 404 |
| Private | Clean browser session | Page title "Missing deck - Archidekt" |
| Private, and Private with Unlisted also ticked | Commander Spellbook `card-list-from-url` | 400 "Decklist not available" |
| Unlisted only | Plain fetch of the deck page | 200, deck data present |

With only "Unlisted" ticked, Commander Spellbook `card-list-from-url` returned 200: `main` (99 entries) and `commanders` (`Kinnan, Bonder Prodigy`). A plain fetch of the deck page also returned 200 (1.59 MB) and contains card groups (`categories`). Archidekt link import is therefore verified for this deck through Commander Spellbook. Not yet examined: what the embedded page data holds beyond card names and groups (printing, tags, prices); this page was fetched once and not analysed further.

## Official Commander Spellbook API

Base `https://backend.commanderspellbook.com/`. OpenAPI schema at `/schema/`. JSON keys are camelCase.

Terms from its API root page: unauthenticated sparse requests ("a few HTTP calls per user interaction"), a named `User-Agent`, under 80 requests per minute, handle `429`, credit and link to commanderspellbook.com.

| Endpoint | State |
|---|---|
| `GET /card-list-from-url` | Verified for Moxfield (above) |
| `POST /card-list-from-text` | In the schema, not called |
| `POST /find-my-combos` | In the schema, not called |
| `GET /variants`, `/cards`, `/templates` | In the schema, not called |

## Tournament and meta data

| Source | Finding | Access |
|---|---|---|
| TopDeck.gg | Documented free API. `POST /api/v2/tournaments` searches completed tournaments and returns standings, decklists, `deckObj` and round tables. The Commander format string is `EDH`. Docs: `topdeck.gg/api/docs`. Spec: `topdeck.gg/openapi.json` | Free API key from `topdeck.gg/developers`, sent in the `Authorization` header. Visible attribution required. Rate limits 50 to 100 requests per minute by endpoint tier, 1,000,000 documents per day |
| cedh.io | Built on TopDeck.gg data plus Commander Spellbook, synced nightly (its FAQ). Stats: conversion score, win rate, play rate, shrunk win-rate delta with interval, meta share. Deck rating = 60% win rate + 40% conversion. Free accounts get 3 deck analyses a month | Not used. Its `/api/*` routes reject plain requests (401) |
| EDHTop16 | Commander and decklist per tournament entry | Plain fetch works |

The owner holds a TopDeck.gg API key. It has not been used yet. It lives in `~/.config/cedh-brain/secrets.env`, outside the project, so it cannot be committed.

### cedh.io sample page (one passive load, no login)

Observed card stat fields: `name, oracle_id, type_line, mana_cost, cmc, image_uri_small, image_uri_normal, entries, wins, draws, losses, top_cuts, win_rate, conversion_rate, conversion_score, conversion_score_delta, play_rate, win_rate_delta, win_rate_delta_shrunk, win_rate_delta_interval {low, high}, entries_without, signal, in_deck`. The commander row adds `color_id` and `meta_share`.

REA `analyze_web_bundle` on that page: 74 scripts observed and analyzed, 24 endpoint candidates, 2 route patterns. Evidence `ev_3917b53d…9fad64`.

## Saved cedh.io analysis (offline layout reference)

`docs/recon/reference/cedh-io-turbo-boy-analysis.htm`: the owner's own saved analysis of one Kinnan deck ("Turbo Boy"), read locally only. It is one deck's snapshot. It is not meta data and not an ingestion mechanism.

Sections on the page, in order:

1. Decklist Stats
2. Commander Stats
3. Quick Insights: High Performers, Hidden Gems, Consider Cutting, Popular Cards Missing
4. Deck Composition: Type Breakdown, Mana Curve
5. Known Combos
6. Commander Trends: Win Rate, Meta Share, Win and Draw Rate by Seat
7. Top Performing Decklists

The saved file holds the rendered page, not the underlying stat fields, so its numbers must be read from the page text.

## Browser session notes

- A clean, unauthenticated browser (headless Chrome 158, omp's Chromium) gets a Cloudflare challenge on Moxfield.
- The browser connection to the owner's own Chrome timed out on every attempt during recon. That path is unverified and is not needed: both Moxfield and Archidekt link import go through Commander Spellbook's documented endpoint, with no browser session and no direct request to either site.
- The isolated browser used for recon was stopped and its temporary profile and downloaded site files were deleted.

## Design rules

- **Importers are independent.** Text or file, EDHTop16, Moxfield and Archidekt each load a deck on their own. Stats, comparison, UI and agents never depend on which importer was used.
- **One normalized deck model, richer than any importer.** Per card: name, quantity, board, optional printing and set, optional tags. Per deck: source URL, importer used, commander list in order (partners and backgrounds keep their order), optional extra boards map (for example "considering"), and a list of import warnings. A field an importer cannot supply is recorded as null (unknown), never dropped or defaulted. Commander Spellbook's `main` and `commanders` shape is that importer's output only, not the internal schema.
- **Both comparison paths are in scope (owner decision).** The second deck comes either from a link the owner pastes or from the top-cut lists for that commander in the tournament data.
- **Metrics are labelled.** A number computed here from TopDeck.gg data is labelled "replicated"; a number from a page the owner saved is labelled "cedh.io". Replicated metrics are not described as identical to cedh.io's until the formulas and the TopDeck history are validated.
- **Playwright has two separate jobs.** Occasional captures of public pages for layout reference, taken once and reused from a saved set; and tests of our own UI. Neither requires private routes or logged-in automation.

## Prior work to port

`/Users/xem/Downloads/kinnan_work/`: Scryfall card database with rulings (`kinnan_card_db.md`), Comprehensive Rules text, Commander Spellbook exports, EDHTop16 meta and decklist scrapes, the paired goldfish simulator. Notes: `/Users/xem/Downloads/Kinnan_Session_Notes.md`.

## Owner decisions so far

- UI: an interactive local web app plus visuals inside the omp chat.
- Comparison: two decks side by side, same commander, with stats, cards, combos, mana sources and a mock primer for the other deck.
- Agents: judge, deck builder and politics personas, all conversational.
- Recon uses Reverse Engineer Anything (REA) on cedh.io and Archidekt.
- Page editing: the owner edits the deck directly on the page (move cards in and out); stats, comparison and the mock primer update live. Agent-driven edits from the page are a possible later addition, not in the first build.
- Mock primer freshness after an edit on the page: sections computed from the deck (stats, card lists, combos, mana analysis) regenerate immediately. Narrative sections written by agents are marked stale, with the deck version they were written for, until the owner asks for them to be rewritten. An edit never triggers agent rewriting on its own.
- Architecture: one local Python library that imports, computes stats and compares decks, callable without a server. A local server, the page, the omp skill and the agents all use that one library (section 1 approved).
- Agents: judge and deck builder only. The politics persona is dropped, because politics is a social skill rather than something this tool can calculate.
- Write path, added to section 1: edits made on the page go through the local server into a versioned deck store (every saved deck keeps its versions), and stats and comparison are recomputed from the saved version. A suggestion store, shared by the chat and the page, holds pending suggestions until the owner applies or dismisses them.
- Text import: extra groups, printings and tags are kept only when the pasted text supplies them. The export formats of Moxfield and Archidekt have not been tested yet, so which of those fields survive an export is unknown.
- Cache freshness: every cached card and ruling records when it was retrieved and can be refreshed on request. Every tournament snapshot records the date range and the filters it was downloaded with (player count, format, type of event). Each result names the data it was computed from, so two results made at different times are not silently mixed.
- Meta data sources (owner decision, revised): the TopDeck.gg API is the live source for tournament data, because EDHTop16's own API was made private about two months ago (owner's report) and EDHTop16 takes its data from TopDeck.gg. EDHTop16 is used only as saved snapshots, compared against TopDeck.gg's results as a cross-check. All field statistics (entries, conversion rate, meta share, win rate and the rest) are computed here from the raw tournament records. The TopDeck.gg key is therefore required. The key has not been used yet.
- Section 3 approved. Every number on a deck is labelled either exact or estimate. Curve, colored pips against mana sources and card types are exact, since they follow from the card list. Cards drawn over a game, combo speed, win conditions and play style are estimates that rest on assumptions, so each shows its reasons and how sure it is. Every field statistic (win rate, conversion, play rate) is shown with the number of entries and top cuts behind it and a small-sample warning.
- Card rating (owner request, modelled on cedh.io): for each card in a deck, compare it with other tournament decks of the same commander. Show play rate, the difference in win rate between decks that run it and decks that don't (shrunk toward the commander's average when few decks run it, with a likely range), the difference in top-cut rate, and the number of decks behind each number. Rate each card Strong, Average or Sub-optimal by a written rule, or "Not enough data" below a minimum sample. Also the four cedh.io insight groups: High Performers, Hidden Gems, Consider Cutting, Popular Cards Missing.
- Correlations within one commander (owner request): cards that appear together more often than chance across that commander's tournament decks, full combos and how the decks running them placed, and groups of decks that share card sets (different builds of the same commander) with each group's record. These show what winning decks play, not what makes them win, and are worded as associations with sample sizes shown.
- Free interaction: the count of zero-mana interactive spells is exact, but whether they can be used depends on conditions (a commander in play, a card to exile, life, alternative costs). Show the count split into always castable and conditionally castable, with the conditions listed.
- Guard against false findings: checking many card pairs, combos and cards at once will throw up associations that are luck. Each association must rest on a minimum number of decks, and is reported with its size and a likely range. The search as a whole is checked for false discoveries (a held-out share of tournaments must show the same result, or a false-discovery limit is applied). Ratings and associations are observational labels and are never shown as proof that a card caused a result.
- Section 3 approved with the safeguard against false findings.
- Editing rules (section 4): only your own deck can be edited. A deck chosen for comparison stays read-only until the owner makes an editable copy of it, which then appears as one of the owner's saved decks. Edits never change the original deck on Moxfield or Archidekt.
- Legality is warned about, never blocked. The checks follow card data, not a fixed rule: cards outside the commander's color identity, more copies than a card allows (some cards allow any number; basic lands are only the common case), banned cards, a commander pairing that is not allowed, and a total that differs from 100 cards (the commander included). Card data comes from Scryfall legality and Oracle text, with tests for the exceptions. A draft may be saved with warnings. A deck with warnings is labelled as not legal until they are fixed.
- Section 4 approved.
- Development discipline (owner instruction): follow ub-mode (`github.com/unclebob/ub-mode`) throughout the build: first make it work, then make it right, then practice. It is installed as a project skill at `.omp/skills/ub-mode/SKILL.md`. Its companion tools (crapper, dryer, mutator) are not installed yet. It asks for a push at the end, and this project has no remote repository yet, so the owner decides on the remote.
- Judge boundaries (section 5): a rules answer must quote the Oracle text or ruling or the Comprehensive Rules rule number it rests on, with the date of the saved data it was checked against. A rules answer and a deck-building opinion are labelled differently. Nothing an agent writes can override legality warnings or combo results computed from source data. Regression tests use the tricky cases from the Kinnan notes: Kinnan's flip versus a search and Opposition Agent, Delighted Halfling mana and what it may pay for, summoning-sick Pili-Pala and noncreature copies, Veil of Summer, and Urza's Saga chapter III.
- ub-mode tools: crapper, dryer and mutator all support Python and JavaScript according to their READMEs. None is installed yet. Local commits can start after `git init` in the project; pushing needs a remote from the owner and is never invented or done automatically.
- Section 5 approved. The owner also asked that the build improve on the design where good coding and testing practice calls for it.
- Section 6 approved. Build order, riskiest data first:
  1. Deck format, text importer.
  2. Card data from Scryfall, then legality warnings.
  3. Early check of tournament data: first use of the TopDeck.gg key, how many tournaments and decklists it returns, whether decklists are complete, whether asking only for "EDH" events yields competitive events, and whether one number from a saved EDHTop16 or cedh.io page can be reproduced for the same date range. A failure here changes ratings, correlations and meta comparison, and is decided before those are built.
  4. Link importers through Commander Spellbook, and the EDHTop16 importer.
  5. Deck stats, then combos.
  6. Field statistics.
  7. Card ratings, insight groups and correlations with the safeguard against false findings.
  8. Local server and page: one deck, comparison, editing, versions and the pending list.
  9. Skill commands and chat visuals.
  10. Judge and builder agents, and the narrative part of the mock primer.
- End-to-end checks on the real system: paste each link type; load and compare two decks; edit, save and return to an earlier version of your own deck; apply one pending suggestion and dismiss another; reproduce one saved cedh.io number within the allowed difference; run the same question through chat and page and get matching numbers.
- Tests: the automated test suite never contacts a site and uses saved copies of responses. Live requests are made only at two planned points: the early tournament-data check (step 3) and the final end-to-end run.
- Repository: local only. The project is a local git repository with no remote; nothing is pushed.

## TopDeck live check

First use of the owner's TopDeck.gg key, from the check script (`scripts/topdeck_check.py`), 2026-12-09. The key was read from `~/.config/cedh-brain/secrets.env` and is not recorded here.

### "Casual EDH", 180 days

`uv run python scripts/topdeck_check.py --days 180 --format "Casual EDH"` completed:

- tournaments: 69
- entries: 1032
- entries with a decklist: 283
- entries with a leader: 212
- distinct leaders: 99
- Kinnan entries: 2
- top leaders: Hearthhull, the Worldseed (17), Captain America, Team Leader (10), Trostani, Selesnya's Voice (9), Ashling, the Limitless (7), Bello, Bard of the Brambles (6), Kraum / Tymna (5), Auntie Ool, Cursewretch (5), Tidus, Yuna's Guardian (5), Hakbal of the Surging Soul (5); 820 entries have no leader

### "EDH", 180 days

`uv run python scripts/topdeck_check.py --days 180 --reference-kinnan-entries 3273` did not return data. Both attempts failed inside the fixed 30-second fetch timeout (`TimeoutError: The read operation timed out`) with no counts printed, so the reference comparison was never reached.

The same query measured directly against the API, outside the client:

| Request | Result |
|---|---|
| 7 days | 200, read in 8 s (through the check script: 315 tournaments, 5315 entries, 2169 decklists and leaders, 366 distinct leaders, 169 Kinnan) |
| 30 days, same body | 200, 81,244,965 bytes in 21.4 s |
| 60 days, same body | 500 after 31.4 s |
| 180 days, same body | 502 after 60.4 s (16-byte error body) |

The payload is large because `columns: ["name","decklist",...]` returns the decklist text and a `deckObj` per entry, not a link. At the current rate a 30-day EDH window holds 1,380 tournaments and 21,990 entries (8,317 with decklist and leader, 707 distinct leaders, 632 Kinnan entries), so a 180-day single request is roughly six times that and is refused upstream before the client's 30-second read timeout is even the limiting factor. The brief's one-request 180-day check is therefore unmet.

### Answers for the step-3 design decision

- **Tournaments and entries:** EDH at 180 days did not return; 30 days returned 1,380 tournaments and 21,990 entries. Casual EDH at 180 days returned 69 tournaments and 1,032 entries.
- **Decklists and leaders:** present but partial. 8,317 of 21,990 EDH entries (30 days) have both a decklist and a leader; the rest have `decklist: null` and no leader. Every row carrying a decklist also carries the commander (`leader`) and a `deckObj`. Casual EDH: 283 of 1,032 entries have a decklist, and only 212 have a leader.
- **"EDH" vs "Casual EDH":** distinct in practice. Casual EDH over 180 days is 69 tournaments against EDH's 1,380 in 30 days, and its leaders are casual commanders (Hearthhull, Captain America, Trostani) rather than the cEDH staples that dominate EDH (Kraum/Tymna, Kinnan, Sisay, Rograkh). Asking for "EDH" alone does yield competitive events.
- **Reference number:** not comparable. The saved page's 3,273 Kinnan entries is for 180 days, while no 180-day EDH result could be obtained. For scale only, 632 Kinnan entries in 30 days extrapolates to about 3,800 over 180 days, in the same order as the reference; this is not a reproduction of the same period.

The one-request long-range limit must be handled before field statistics can be computed from a 180-day history: the documented `start`/`end` filters split the range into request-sized windows, with results deduplicated by `TID`.

## Plan 2 live download

Run on 2026-12-09 and 2026-12-10 from `master` (code `7e5cf2c` and later), one year of TopDeck.gg tournaments (`format: EDH`), 14-day windows, 13 seconds between requests.

### What the downloads did

| Run | Requests | Seconds | Result |
|---|---|---|---|
| First, standings without `id` | 54 | 2,031 | Finished cleanly: 13,799 tournaments, 237,325 entries, 94,766 with a complete deck, 1 malformed record skipped, 140,016,888 bytes. **Unusable for conversion.** |
| Second, with `id` | not counted (the script prints its summary only at the end) | 2,438 until it stopped | Saved every window up to 15 days before the newest tournament, then TopDeck.gg answered HTTP 502 on the standings request of the final window and the script stopped. |
| Tail, `--days 21 --window-days 7` | 6 | 208 | Filled the missing days. Final snapshot below. |

Final snapshot: **13,801 tournaments, 237,324 entries, 94,781 entries with a complete deck (39.9%), 146,356,087 bytes**, 2025-12-10 to 2026-12-10.

### Defects the real data found, which the saved samples hid

1. **Standings carried no player id.** The request asked for `name`, `decklist`, `wins`, `draws`, `losses`. Without `id` a standing could never be matched to the players of a top cut, so every conversion rate read 0.0%. Fixed by asking for `id` (commit `7e5cf2c`). A live three-day check returned an id on 928 of 928 standings rows and matched 44 of 44 top-cut players. A top cut whose players match no standing is now unknown, not a miss.
2. **A single 502 aborted a 40-minute run.** The client retried only HTTP 429. It now retries 429, 502, 503 and 504 once, waiting at least 13 seconds; a second failure still raises.
3. **Statistics were year-wide only.** Added `--since-days N` to the comparison script and the page server, with the window anchored on the newest saved tournament.

### Check against the saved cedh.io page for the same commander

The saved page (`docs/recon/reference/cedh-io-turbo-boy-analysis.htm`, default view) shows for Kinnan, Bonder Prodigy: meta share 7.2% of all decks, commander win rate 21.9% over 3,406 decks, conversion score 119, 15,313 recorded games.

Ours, last 180 days before the newest saved tournament (`topdeck_compare.py --since-days 180`):

| Figure | cedh.io saved page | This tool | Difference |
|---|---|---|---|
| Entries (decks) | 3,406 | 3,460 | +54 (+1.6%) |
| Win rate | 21.9% | 22.0% | +0.1 points |
| Conversion score | 119 | 118.8 | -0.2 |
| Meta share | 7.2% | 7.1% | -0.1 points |
| Games | 15,313 | 15,531 | +218 (+1.4%) |

Within 2% on every count and 0.2 points on every rate, so the field statistics are reproduced. The earlier reference of 3,273 entries does not appear in the saved page (the file contains neither `3273` nor `3,273`); its headline shows 3,406 decks, so that is the figure used here. The two sources cannot match exactly: the saved page's own date range is not recorded in the file, and TopDeck.gg entries added later change the counts.

Over the full year the comparison script also gives: 6,863 Kinnan entries, win rate 21.5% over 30,591 games, conversion rate 30.0% over 6,187 entries in tournaments with a known top cut. For the last 180 days: conversion rate 30.8% against a field baseline of 26.9% (all entries in known-cut tournaments); win rate of covered entries 19.7% against 19.9% for all entries.

### Quality gates on the final tree

Run on `master` after the merge. The three tools needed `tree-sitter-language-pack==1.5.0` pinned in each tool's own venv (version 2.1.0 removed the `download` function they import; 1.9.0 and later fail to parse bytes with tree-sitter 0.27). The mutator needs `--no-coverage`.

| Gate | Result |
|---|---|
| crapper (`src/cedh_brain` and `scripts`) | Worst complexity 8 (`import_deck_url`, `_commander_pairing_warnings`). The first pass found `normalise` at 12 and the compare script's `report` at 14; both were split. |
| dryer (threshold 0.8) | No duplicate candidates found. |
| mutator on `fieldstats.py` | 32 sites, 32 killed, 0 survived. Earlier passes left survivors at lines 50 and 84 (pinned by two tests) and one on a partly unknown W/D/L record (pinned by a third). |
| Suite | 149 passed. |

### Deliberately not done

- The saved page's `Showing data from` date range is not recorded, so the comparison is within the tolerance above rather than exact.
- Partner decks are counted under both commanders, so meta shares can sum above 100%.
- A tournament that was still running at download time keeps its first, partial record, because a rerun only adds tournaments not already saved.

## Plan 3 live checks

Run on 2026-12-10 from the `plan-3-deck-stats` branch. All three deck links were loaded through `scripts/deck_report.py`; no login, no browser.

### The three importers on real links

| Source | Link | Result |
|---|---|---|
| EDHTop16 decklist page | `edhtop16.com/tournament/mana-masters-winter-2026/decklist/1N4T28IVAAM7AP2SFVI1ceizYt73` | Sisay, Weatherlight Captain, 99 main cards plus the commander, 0 legality warnings. Credit line `Deck list from EDHTop16` printed. |
| Archidekt (owner's deck, Unlisted) | `archidekt.com/decks/28932326/cedh_artifact_kinnan_deck` | Kinnan, 99 main cards plus the commander, 0 warnings, 23 combos included. The deck stayed Unlisted. |
| Moxfield | `moxfield.com/decks/Mi4yPy0jFUGPx6pI5x3OVw` | Kinnan, 99 main cards plus the commander, 0 warnings, 5 combos included. |

### What the live run found that saved samples hid

1. **Card lookups were rate-limited.** The first live run asked Scryfall for one card per request. After about 30 cards Scryfall answered HTTP 429, "try again after 60 seconds, failure to act will result in a network block", with `Retry-After: 51`. The card store had no rate-limit handling. Two changes: it now waits the `Retry-After` once and stops on a second 429 with the seconds to wait, and it requests cards through Scryfall's documented bulk route `POST /cards/collection` (up to 75 per request), at most four requests a second. A 100-card deck is now at most 2 requests cold and none warm (checked on all three decks: the card cache grew from 30 to 199 files in a few requests). One extra diagnostic request was made while the first limit was still running; nothing was sent for several minutes after that, and no block followed.
2. **The bulk route needs the front face.** A real response showed `Esika, God of the Tree // The Prismatic Bridge` is not matched, `Esika, God of the Tree` is; a missing card comes back in `not_found`. The store sends front-face names and matches results back by front face.
3. **A real deck report was 661 lines long** because Commander Spellbook lists 567 combos one card away. The printed report now shows the first 10 and a count of the rest; the data keeps all of them.
4. **EDHTop16 decklist pages are server-rendered with the full list in embedded page data** (`decklistItems`, with the commander under `commander.cards`); the importer reads that, not the visible text.

### Check against the owner's Kinnan notes

The notes (`Kinnan_Session_Notes.md` section 7) say: blue is 59% of pips but 38% of production, green 41% of both; about 9 blue pips are on cards normally cast for free.

| Figure | Notes | Owner's V0 working list | Current Archidekt deck |
|---|---|---|---|
| Blue share of pips | 59% | 60.0% (42 of 70) | 56.5% (39 of 69) |
| Green share of pips | 41% | 40.0% (28 of 70) | 43.5% (30 of 69) |
| Blue pips on free-cast cards | about 9 | 10 | 9 |
| Blue share of production | 38% | not reproduced | not reproduced |

The pip figures agree with the notes within the changes made to the deck since (the V0 list is the older one; the current deck has swapped cards). The free-cast figure agrees (9). **The 38% production figure is not reproduced.** Our source share counts, per color, each land and each nonland card that Scryfall lists as producing it, and divides by the total over all five colors: blue 24.5% of all sources, or 48.6% of the blue-plus-green sources. Neither is 38%, and the notes do not say how production was counted, so the difference is unexplained and no rule was tuned to match it. One known cause of distortion: Birds of Paradise and similar cards produce all five colors and add to W, B and R sources in a two-color deck; restricting the share to the commander's color identity is a candidate change for the page.

Counted by hand against the list file `tests/fixtures/spellbook/kinnan-decklist.txt` (100 cards): **25 lands** (24 by a first count; Shifting Woodland is a land and was missed), **9 nonland cards at mana value 0** (Chrome Mox, Lotus Petal, Mox Amber, Mox Diamond, Mox Opal, Pact of Negation, Paradise Mantle, Summoner's Pact, Walking Ballista; Treasure Vault is an artifact land and is left out of the curve). Both agree with the report. Curve buckets from the report: 3: 22, 1 and 2: 18 each.

### Quality gates

Run on the plan 3 branch with the same tools as plan 2 (`tree-sitter-language-pack==1.5.0` pinned in each tool's venv; mutator with `--no-coverage --mutate-all`).

| Gate | Result |
|---|---|
| crapper (`src/cedh_brain` and `scripts`) | Worst complexity 9 (`_face_fields`, `tag_summary`). `_matching_json` was at 10 and was split. |
| dryer (threshold 0.8) | No duplicate candidates found. |
| mutator | `importers/edhtop16.py` 41/41, `importers/load.py` 4/4, `cards/resolve.py` 2/2, `cards/store.py` 45/45, `fetch.py` 4/4, `deckstats/composition.py` 10/10, `mana.py` 19/19, `hands.py` 52/52, `tags.py` 18/18, `combos.py` 14/14, `profile.py` 50/50, `report.py` 50/50: all killed, 0 survived. The first pass left 28 survivors in seven files and 6 more in the card store; each is now pinned by a test. Three redundancies were removed and one latent `IndexError` on a truncated page was fixed along the way. |
| Suite | 529 passed. |

### Known limits carried forward

- A card name Scryfall matches under a different spelling (an accent, say) is in neither `data` nor `not_found`; the lookup then stops with an error naming it instead of showing the card as missing. Worth handling when the page edits decks.
- Modal double-faced cards with a land back are never counted as lands or as mana sources; transform cards with a land back are counted by their produced mana.
- Counted categories are text rules; tutors and effects they do not recognise are not categorised, which the report says.
- Source shares count all five colors, which is misleading for a two-color deck with five-color producers.

## Plan 4 calibration and live checks

Run on 2026-12-10 from the `plan-4-ratings` branch, over the full 180-day tournament snapshot (TopDeck.gg, local). `field` = 3,460 Kinnan entries, 1,547 distinct players.

### Calibration (Task 8 step 2), before-and-after the working thresholds

The plan's working thresholds (Strong at `>= +0.01` shrunk win rate with `low > 0`, Sub-optimal mirrored, Hidden Gem `>= +0.01` with `low > 0`, High Performer `>= +0.005`) were left UNCHANGED: the distribution shows no clear reason to move them, and tuning to match a page is forbidden by the plan. Recorded instead.

- 337 of the 1,092 field cards meet both sample minimums (30 decks with, 30 without, 5 players per side) and are rated. `tau2 = 0.000876` (real between-card spread, not pure noise).
- `win_delta.shrunk` deciles: −7.4, −3.2, −2.1, −1.5, −0.7, +0.3, +0.8, +1.7, +2.7, +3.9, +6.5 points.
- Ratings across all 1,092 cards: Strong 67, Average 207, Sub-optimal 63, Not enough data 755 (so 20% of the RATED cards are Strong and 19% Sub-optimal — slightly above the plan's '5 to 15%' aim; this is recorded, not fixed, because the reference match below is already good and the plan says to change a threshold only for a clear reason).

### Check against the saved cedh.io Turbo Boy page (Task 8 step 3)

The saved page (git-ignored, one deck's snapshot; its date range is not recorded in the file) lists for this Kinnan deck: Hidden Gems `Sanctum Weaver +4.92%`, `Disciple of Freyalise // Garden of Freyalise +4.88%`, `Prime Speaker Vannifar +3.60%`, `Knacksaw Clique +2.90%`; High Performer `Gene Pollinator +1.28%`; Consider Cutting `Muddle the Mixture` (4% play), `Urza's Saga` (6%), `Pia, Aether Ascetic` (12%), `Walking Ballista` (22%), `Shifting Woodland`; Popular Cards Missing `Verdant Catacombs` 73% play, `High Fae Trickster` 66%, `Commandeer` 57%, `Mirrormade` 52%, `Flash Photography`.

Ours (same commander, last 180 days; deck = the owner's `tests/fixtures/spellbook/kinnan-decklist.txt` working list):

| Group | Agrees | Notes |
|---|---|---|
| Hidden Gems | **Sanctum Weaver +5.24 points is our #1**, matching the page's #1 (+4.92) in sign and size | Different unpublished shrinkage and window, so size is approximate only. |
| | Knacksaw Clique is our HIGH PERFOMER at +3.76, the page's HIDDEN GEM at +2.90 | Its play rate crosses our 25% popular/popular boundary but not the page's; a threshold-line difference, not a contradiction. |
| Consider Cutting | **Muddle the Mixture and Walking Ballista both appear** (ours −4.64 and −3.97 points) | Matches the page's two named cards. The page's other three (Urza's Saga, Pia, Shifting Woodland) are below our play-rate floor for a Star, so they fall out differently. |
| High Performers | no overlap with the page's one example (Gene Pollinator) | Small group; top-5 differences are expected. |
| Popular Cards Missing | ours lists Flusterstorm, Clever Impersonator, Swan Song, Rhystic Study, Fellwar Stone; the page lists fetch-lands and free counters (Verdant Catacombs, High Fae Trickster, Commandeer, Mirrormade) | Different missing set — the deck differs from the saved 'Turbo Boy' snapshot, and play-rate windows differ. Not a contradiction. |

Conclusion: the strongest signals agree (Sanctum Weaver as the top Hidden Gem, Muddle the Mixture and Walking Ballista in Consider Cutting). We do NOT claim the page's numbers are reproduced — its shrinkage formula is unpublished and its date range unknown — only that the named strong signals match in direction and rough size.

### Live checks (Task 8 step 4)

- `scripts/deck_ratings.py` on the owner's Archidekt deck `https://archidekt.com/decks/28932326/cedh_artifact_kinnan_deck` (Unlisted): exit 0, four sections + credits, about 46 s. Deck stayed Unlisted.
- The same script and `deck_report.py` both load and run; one Commander Spellbook pool request was made (the plan's one approved request) and the Scryfall requests reused the master card cache.
- The report prints exactly once `Data provided by TopDeck.gg` with `Combos from Commander Spellbook` and `Card data from Scryfall`.

### Gates and a live-run defect found (completing Task 8 step 1)

- crapper: after splitting `combo_associations` (was 15) worst complexity is 9 (`_face_fields`, `_sources`, `tag_summary`). dryer clean.
- A defect only a live run could find: `scripts/deck_ratings.py` imported shared helpers from `scripts.deck_report`, which works under pytest (which adds the project root to the path) but failed with `ModuleNotFoundError: No module named 'scripts'` when run as `uv run python scripts/deck_ratings.py`. The shared source-reading helpers moved to `src/cedh_brain/cli.py` (with byte-identical messages, pinned in `tests/test_cli.py`); both scripts now import them from the library.

## Plan 5 live checks (2026-12-11)

Real snapshot (13,801 tournaments), `scripts/package_analysis.py`. cedh.io figures come from pages the owner saved by hand; they are sanity targets, not oracles.

| Check | Ours | cedh.io (saved page) | Reading |
|---|---|---|---|
| Thrasios / Tymna, all time, field | 2,616 decks | 2,223 decks in the 10-card package at 59.5% inclusion, which implies about 3,700 decks | Different counts: their "all time" starts 1 June 2025, our snapshot holds one year; their field is not the same set of decks. Not reproduced; unexplained. |
| Ten-card package (Demonic Tutor, Mystic Remora, Orcish Bowmasters, Scrubland, Flusterstorm, Tundra, Force of Will, Chord of Calling, Veil of Summer, Esper Sentinel) | 1,563 of 2,616 = 59.7% inclusion, win rate 20.0% (rest 21.1%, field average 20.4%), conversion 115.2 | 59.5% inclusion, win rate 20.3% (-0.14 vs average 20.4%), conversion 113 | Inclusion, win rate and conversion agree within noise. Their decks (2,223) differ from ours (1,563): they count entries in a wider window; shares agree. |
| Kinnan, 180 days, Devoted Druid + Machine God's Effigy | 538 of 3,458 = 15.5%, win rate 21.3% (rest 22.0%), conversion 112.3 | 1,392 decks, 17.8%, win rate 21.6%, conversion 112 | Win rate and conversion agree; deck count and inclusion differ (their 1,392 at 17.8% implies a field of about 7,800 decks, ours is 3,458; plan 4 found 3,406 vs 3,460 on the commander's own page). Likely their pages mix windows. Recorded, not tuned. |
| Memory and time | peak RSS 285 MB, 31 s wall including a 16 s snapshot load, for a package with the elsewhere pass over all 94,781 decks | — | The one-set-at-a-time pass is fine at this size. |

Interval rule found by this run: with 1 or 2 players on a side the clustered interval was degenerate (Najeela: 2 players, -18.0 points, interval -20.3 to -15.8). A difference and an interval now print only when each side has at least 5 players with a known result.

Gates on the branch: crapper worst CC 9, dryer none, every mutant killed on each new or changed file.

## Plan 6 live checks (2026-12-11)

`scripts/threat_analysis.py` on the pod of the saved cedh.io threat page (Kraum / Tymna, Kinnan, Thrasios / Yoshimaru, Tayam), 180 days, one cached Commander Spellbook request per commander, 21 s with warm caches for three of them.

| Kraum / Tymna combo | Ours (field 3,630 decks) | cedh.io (saved page, 6 months) |
|---|---|---|
| Underworld Breach + Lotus Petal + Brain Freeze | 99.7% | 99.8% |
| Underworld Breach + Lion's Eye Diamond + Brain Freeze | 99.6% | 99.7% |
| Tainted Pact + Thassa's Oracle | 96.9% | 97.0% |
| Demonic Consultation + Thassa's Oracle | 95.3% | 95.5% |
| Underworld Breach + Lion's Eye Diamond + Wheel of Fortune | 40.8% | 40.8% |
| Smothering Tithe + Underworld Breach + Wheel of Fortune | 40.4% | 40.3% |

Play rates agree within 0.2 points. Win-rate deltas near 0 for the 97% combos agree with theirs (ours +0.34 and -0.00, theirs +0.00 and -0.02). Their numbers are deltas against the commander average and ours are matching versus the rest, so the Wheel of Fortune combos read -3.4 against their -2.0; the two readings are both printed.

The owner's Archidekt Kinnan deck, `deck_ratings.py`: 38 s with one added cached Spellbook request (23 combos in the deck, 3 one card away). Deck-versus-deck was exercised by tests with fakes only; no live Spellbook run was made for it.
Gates: crapper worst CC 9, dryer none, every mutant killed on each new or changed file by its implementer.

## Plan 6b lab results

Full calibration run on master, 2026-12-11: `scripts/lab_calibrate.py`, default mode — 300 simulated fields per
scenario (seeds 1-300), 900 card runs per coverage/ratings scenario, pair-power cells capped at 150 runs; local
simulation, no network; runtime 3m18s. Every table below is printed by the script and reproducible from it.

### Interval coverage (matching versus the rest, 95% Wilson interval)

| scenario | players | scored | covered | coverage | 95% low | 95% high | mean width (points) |
|---|---|---|---|---|---|---|---|
| no clustering | 400 | 900 | 861 | 0.957 | 0.941 | 0.968 | 7.985 |
| strong clustering | 100 | 900 | 891 | 0.990 | 0.981 | 0.995 | 11.327 |
| 30 players | 30 | 900 | 895 | 0.994 | 0.987 | 0.998 | 13.720 |
| 10 players | 10 | 900 | 891 | 0.990 | 0.981 | 0.995 | 17.216 |
| 5 players | 5 | 900 | 775 | 0.982 | 0.970 | 0.989 | 18.003 |
| 20 players, no skill spread | 20 | 900 | 820 | 0.911 | 0.891 | 0.928 | 7.550 |

Not scored: 111 of the 5-player card runs (a side under 5 players prints no interval, plan 5). Finding rule: any
coverage under 90%. None of the six scenarios is under 90%; the closest is 20 players with no skill spread (0.911,
below the nominal 95% while every clustered-with-skill scenario covers above it).

### Shrinkage: root mean squared error against the truth, by decks with the card

| decks with the card | card runs | RMSE raw (points) | RMSE shrunk (points) | shrunk closer |
|---|---|---|---|---|
| 30 to 99 | 816 | 2.471 | 1.343 | yes |
| 100 to 199 | 1967 | 2.031 | 2.190 | no |
| 200+ | 817 | 1.883 | 1.161 | yes |

FINDING: at 100-199 decks the shrinkage hurts (RMSE 2.190 vs 2.031 raw). For the one real +6 point card in that bin
the raw error is +0.029 points and the shrunk error -4.680: with a mostly-null card population the shrinkage pulls a
real large effect about 4.7 points toward the field mean - it buys stability on the nulls with accuracy on standouts.

### False ratings (zero-effect cards rated Strong or Sub-optimal)

| scenario | players | rated card runs | Strong | Sub-optimal | false share | 95% low | 95% high |
|---|---|---|---|---|---|---|---|
| no clustering | 400 | 3300 | 29 | 44 | 0.022 | 0.018 | 0.028 |
| strong clustering | 100 | 3300 | 10 | 2 | 0.004 | 0.002 | 0.006 |
| 30 players | 30 | 3300 | 0 | 22 | 0.007 | 0.004 | 0.010 |
| 10 players | 10 | 3299 | 6 | 2 | 0.002 | 0.001 | 0.005 |
| 5 players | 5 | 2863 | 10 | 8 | 0.006 | 0.004 | 0.010 |
| 20 players, no skill spread | 20 | 3300 | 103 | 80 | 0.055 | 0.048 | 0.064 |

Finding rule: any false-discovery rate over 10%. None is; the worst is the 20-player no-skill scenario at 5.5%.

### False associations (zero-effect card pairs through the BH + hold-out family)

| scenario | players | pair tests | confirmed | confirmed per test | runs with a confirmed pair | 95% low | 95% high |
|---|---|---|---|---|---|---|---|
| no clustering | 400 | 7301 | 1 | 0.000 | 0.003 | 0.001 | 0.019 |
| strong clustering | 100 | 7373 | 1 | 0.000 | 0.003 | 0.001 | 0.019 |
| 30 players | 30 | 7226 | 2 | 0.000 | 0.007 | 0.002 | 0.024 |
| 10 players | 10 | 7281 | 3 | 0.000 | 0.010 | 0.003 | 0.029 |
| 5 players | 5 | 7383 | 1 | 0.000 | 0.003 | 0.001 | 0.019 |
| 20 players, no skill spread | 20 | 7308 | 1 | 0.000 | 0.003 | 0.001 | 0.019 |

Confirmed per test is at most 0.001 and runs with a confirmed pair 0.3% to 1.0% everywhere: no finding.

### Power of the Strong rule (+1, +2 or +3 point card in a field of 11 zero-effect cards)

| scenario | decks with the card | found at +1 | found at +2 | found at +3 |
|---|---|---|---|---|
| no clustering (400 players) | 30 | 0.003 | 0.010 | 0.010 |
| no clustering (400 players) | 60 | 0.007 | 0.013 | 0.040 |
| no clustering (400 players) | 120 | 0.037 | 0.063 | 0.153 |
| no clustering (400 players) | 240 | 0.020 | 0.080 | 0.160 |
| strong clustering (100 players) | 30 | 0.000 | 0.000 | 0.003 |
| strong clustering (100 players) | 60 | 0.003 | 0.007 | 0.013 |
| strong clustering (100 players) | 120 | 0.007 | 0.013 | 0.033 |
| strong clustering (100 players) | 240 | 0.003 | 0.003 | 0.030 |

At 20 decks the power is 0.000 in both scenarios. FINDING: the Strong rule never reaches 80% power - the best cell is
16.0% (+3 points, 240 decks, no clustering) and 3.0% with strong clustering. Plan 4's Strong rule almost never fires
for 1-3 point effects.

### Power against the number of other cards in the field (240 decks, cells capped at 150 runs)

| scenario | other cards | found at +3 | found at +6 |
|---|---|---|---|
| no clustering | 11 | 0.153 | 0.607 |
| no clustering | 100 | 0.000 | 0.100 |
| strong clustering | 11 | 0.020 | 0.213 |
| strong clustering | 100 | 0.000 | 0.000 |

FINDING: with many mostly-null cards the estimated between-card spread is 0, every card is pulled to the average, and
a lone standout is never rated Strong: rating power depends on the field's card population, not only on the card's own
effect.

### Few-player rule (clustered interval without the 5-player minimum, 300 card runs per row)

| players holding the card | skill spread | scored | covered | coverage | 95% low | 95% high |
|---|---|---|---|---|---|---|
| 3 | 0.080 | 300 | 293 | 0.977 | 0.953 | 0.989 |
| 4 | 0.080 | 300 | 296 | 0.987 | 0.966 | 0.995 |
| 5 | 0.080 | 300 | 299 | 0.997 | 0.981 | 0.999 |
| 8 | 0.080 | 300 | 300 | 1.000 | 0.987 | 1.000 |
| 3 | 0.000 | 300 | 267 | 0.890 | 0.850 | 0.921 |
| 4 | 0.000 | 300 | 275 | 0.917 | 0.880 | 0.943 |
| 5 | 0.000 | 300 | 274 | 0.913 | 0.876 | 0.940 |
| 8 | 0.000 | 300 | 282 | 0.940 | 0.907 | 0.962 |

FINDING: with skill spread 0.080 nothing is under 90%, so plan 5's 5-player minimum is conservative there. With no
skill spread the 3-player coverage is 0.890 - under the 90% finding line - and 4 and 5 players sit near 0.91-0.92:
the 5-player minimum is justified in the no-spread case.

## Plan 7 live run (2026-12-11)

`scripts/serve.py` on the real snapshot (`data/topdeck/snapshot.jsonl.gz`, 13,801 tournaments, 2025-12-10 to
2026-12-10) at `http://127.0.0.1:8791`, driven with Playwright/Chromium. Screenshots: `docs/recon/plan7-1*.png`
through `plan7-12*.png`. The browser made no request to any other host; the page console and `pageerror` stayed
empty for the whole run.

Flow and timings (measured in the driving scripts):

| Step | Time | Notes |
|---|---|---|
| Paste the Archidekt link, show statistics (warm card/combo caches) | 1.0 s | first import of the session, cold, took about 25 s of which the Archidekt fetch and Scryfall look-ups for the deck's cards |
| Open a card's detail panel | 0.07 s | Sol Ring: play rate 98.5% (counted, 3407 of 3458 decks), win rates 21.9% with / 25.1% without, each with its sample size and interval |
| Save the preview as the owner's deck | 0.28 s | saved as `artifact-kinnan-3`, version 1 |
| Load a pasted Thrasios / Tymna pair list as a preview | 22.75 s | field 1464 decks in the window; the pair's first Spellbook request |
| Edit screen: add Sol Talisman, remove Arcane Signet, save version 2 | ~2 s | the draft showed "101 cards; a Commander deck has 100" as a live warning, applied and labelled not legal until saved; the saved version recorded legal |
| Apply suggestion s0001 (Mana Confluence → Rhystic Study, made by the library as `builder`) | a few seconds | became version 3, note "applies suggestion s0001"; the suggestions screen showed "Applied as version 3" |
| Dismiss suggestion s0002 (pure cut of Ancient Tomb, `judge`) with a note | < 1 s | deck unchanged; the row shows the dismissal note |
| Revert to version 1 | < 1 s | became version 4 "returns to version 1"; the version list shows each version's added/removed cards and legality |
| Package screen (Kinnan, include Sol Ring) | 0.7 s cached | **equals `package_analysis.py --json` for the same filter exactly**: 3407 of 3458 decks, share 98.5%, win rate 21.9% (3351 of 15300, 1531 players) against the rest 25.1% (57 of 227, 32 players) |
| Threat screen (Kinnan; Kraum/Tymna; Thrasios/Tymna; Tayam) | the slowest first pass of the run (part of a 6.4-minute block with the package and compare first passes) | four tabs as designed |
| Compare the saved Kinnan deck against a pasted pair list | 0.3 s cached | second deck read-only with "make an editable copy"; the copy became its own saved deck |
| Window filter 180 → 365 days | 48.7 s | recomputed the deck analysis over all 13,801 tournaments; the bar and the field changed together (field 6857 decks, 30561 games, 2417 players) |

Requests made: three Archidekt imports of the owner's deck (read only; the deck stays Unlisted), a handful of
Scryfall card fetches through the polite cached path (most of the deck's cards were already cached from earlier
plans' runs), one Commander Spellbook request for the pair deck's combos and the threat screen's pod requests
(the Kinnan ones were cached from plan 6's run). No TopDeck requests.

Problems found by the live run and what was done:

1. **A card panel gave a misleading "n/a" reason.** Opening the commander itself as a card said "n/a (no field
   decks for this commander in the window)" although the field has 3458 decks — the reason text was hard-coded
   for every missing usage row. Fixed: a card with no row in a non-empty field now says the commanders have no
   card row of their own; the empty-field reason is kept for an empty field (commit
   "Say when a card has no usage row…", with a pinning test).
2. **One import of the same Archidekt deck appeared to differ.** The import at 18:18 seemed to lack Banishing
   Knack (99 rows, no such text on the edit screen) while two later imports of the same deck contain it (99
   cards). Unexplained; possibly an Archidekt response difference between fetches. Worth watching, not acted on.
3. The live run created several deck ids while its driving script was being debugged; the extra saved decks
   (`artifact-kinnan-1`, `artifact-kinnan-2`) and their suggestion folders were deleted again. What remains is
   `artifact-kinnan-3` (four versions, three suggestions in their lifecycle states) and the "Pair sample"
   editable copy made from the comparison screen.

## Plan 9 UI verification

Verified on the owner's machine against the real snapshot (13,801 tournaments) served from the plan 9 worktree, in a
real Chromium through Playwright.

Screens and widths (screenshots under `docs/recon/`): the "before" record of the plan 7 page is
`plan9-before-{load,deck,edit,package,compare}-{1440,768,360}.png` (the old page had one theme only). The "after"
record of the redesigned page is `plan9-after-{deck-1440,deck-768,deck-360,deck-1440-night,edit-1440-night,
suggestions-1440,package-1440,package-360,threat-1440,compare-1440,compare-360,pair-1440,pair-360}.png`.

What was exercised, with results:

- The owner's Archidekt deck (`archidekt.com/decks/28932326`, unlisted; read-only) loaded through the page and the
  summary dashboard filled: commander image, colour icons, Deck Rating (derived from the per-card ratings, the shares
  stated under it), Cards Analyzed 98 of 98, Meta Share, Cmdr Win Rate, Conv. Score, Total Games, with the window and
  size selectors under the rows. Win Rate Δ / Conv. Δ honestly read "n/a" with their reason on this data.
- A partner pair (Thrasios / Tymna) pasted as text: both card images, the "A / B" label, all eight figures, no page
  errors. (The saved `pair-sample-4` deck from the plan 7 live run has no commander recorded, so its analyses answer
  "unloadable deck: the deck names no commander" — the page says so plainly rather than guessing.)
- Edit and save a version, apply/dismiss a suggestion, package analysis, pod threat analysis (two commanders), and
  compare with a saved deck — driven by the Playwright suite against the fakes (tests/test_page_deck.py,
  test_page_work.py, test_page_plan9.py), and the screens shown above on the real snapshot.
- Top decklists: the commander's best recorded lists are shown per window with *Open* (read-only preview) and
  *Compare* (takes the list into the compare screen through a preview token) — `GET /api/decks/entry`.
- Themes: system preference by default, the toggle switches both themes (computed backgrounds checked), the choice
  survives a reload; measured body-text contrast: day 16.98:1, night 12.95:1; nav accent day 5.63:1, night 7.38:1.
- Keyboard: Tab reaches the form, saved decks and per-deck actions in order; keys 1–4 switch screens; ? opens the
  shortcut list; Escape closes the card panel (a card that finished loading after Escape no longer reopens it).
- No horizontal overflow at 360 px and 768 px on every main screen (Playwright assertion on each screen hash).
- Mutation gate note: the first `analyses.py` run failed its baseline (exit 2) because the mutator runs the baseline
  in a sandboxed worker where a relative `.venv/bin/python` test command does not exist; every wrapper run therefore
  passes an absolute test command now. The first background loop's exit codes were unusable (they captured `tail`'s
  exit), so every file was rerun alone with the real exit code captured in its log.
- Two browser tests failed once on master after the merge and were fixed at the cause: card images keep loading
  (lazily) after the test has navigated away, so a request snapshot taken too early saw an in-flight image and read it
  as site traffic. The search test now waits for the request stream to go quiet before it snapshots, and counts only
  non-image requests as a violation; the fixture's default wait timeout was raised so a loaded machine cannot fail a
  screen's first render. The rule these tests pin is exact: the page may request card images only — every external
  request must be of resource type image (any other external request, script, style or font, fails the test).

package), the whole-suite rerun on master, and the final merge.

## Plan 8 live checks (2026-12-11)

The spec's end-to-end step 6, the same question through the chat route and the page route:

- Deck: the saved deck `artifact-kinnan-3` (the owner's Archidekt Kinnan list, version 4), field window the default
  180 days, no size filter. Page route: `GET /api/analysis/ratings?deck=artifact-kinnan-3` from
  `scripts/serve.py --data <project data>` on 127.0.0.1. Chat route: the same deck's card list exported from the
  page's deck detail (`/version/deck`), piped as pasted text to `scripts/deck_ratings.py --json`.
- Result: every figure matches exactly — field (3458 decks, 1546 players, 15524 games), the window (2026-06-13 to
  2026-12-10), all 98 card rating rows, warnings, the four insight groups, associations, composition against the
  field and deck combos. The page and the chat read the same library objects, so the numbers are the same numbers.
- Requests made: none to any site for this check. The page route answered from the workspace's analysis cache and the
  snapshot on disk; the chat route read the same snapshot and the cached card and combo records (`data/cards`,
  `data/combos`) with no request, because the deck was already analysed in the plan 7 live run.

Note on the saved rulings fixture: its rulings text was copied verbatim from the owner's saved Kinnan card database
(`kinnan_card_db.md`), not captured from a live Scryfall response; that copy keeps no Scryfall dates or sources, so
dates print "date not saved". A real captured response would replace it at the next live card check.
