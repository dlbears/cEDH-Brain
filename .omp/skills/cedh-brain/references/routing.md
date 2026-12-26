# Routing: question to script

Run from the project folder (the checkout root; `git rev-parse --show-toplevel` prints it) with
`.venv/bin/python scripts/<name>.py`. Every script has `--help`.
A deck argument is a deck link (Moxfield, Archidekt, EDHTop16), a path to a text file, or `-` for text on standard
input. Window flags: `--since-days N` (default 180, counted back from the newest saved tournament) or `--all-time`
(every saved tournament), and `--min-players N` to keep only tournaments of at least N players.

## Deck questions

| Question | Command | Prints (section [label]) |
|---|---|---|
| Legality, composition, mana, hands, combos, play profile of one deck | `scripts/deck_report.py DECK [--json]` | Legality [exact]; Composition [exact]; Mana [exact]; Opening hands [exact]; Counted [counted]; Combos [exact]; Profile [estimate] |
| Card ratings, insights, associations and combos of one deck against its commander's field | `scripts/deck_ratings.py DECK [--since-days N \| --all-time] [--min-players N] [--refresh-combos] [--json]` | Field [exact]; Composition against the field [counted]; Card ratings [estimate]; Insights [estimate]; Associations [estimate]; Combos against the field [estimate] |
| Two decks of the same commander side by side | `scripts/deck_compare.py FIRST SECOND [window flags] [--refresh-combos] [--json]` (only one of the two may be `-`) | Cards [exact]; Composition [counted]; Mana [counted]; Tags [counted]; Combos [exact]; Field ratings [estimate] |

Notes:
- `deck_report.py` needs no snapshot; `deck_ratings.py` and `deck_compare.py` need the snapshot and each deck's
  commander field (`scripts/topdeck_fetch.py` provides both). A missing snapshot exits 1 with the message to run the fetch.
- With `--json`, the report objects print their `to_dict()`: the same numbers as the text, for quoting exactly.
  `deck_report.py --json` keys each section with `title`, `basis` and `lines`. `deck_ratings.py --json` keys the field,
  ratings, insights, associations, composition, deck combos and credits.
- A deck with no commander line gets no field: the report says so and does not ask Commander Spellbook.

## Field and package questions

| Question | Command | Prints |
|---|---|---|
| Decks of a commander that hold (or do not hold) some cards, against the field: what does a package do? | `scripts/package_analysis.py (--commander "A / B" \| --deck DECK) [--include CARD]... [--exclude CARD]... [--any CARD]... [window flags] [--json] [--data DIR]` | Filter [exact]; Package [counted]; Matching versus the rest [estimate]; Trend [counted]; Best results [exact]; Elsewhere [estimate] |
| How does one card perform in a commander's field? | `scripts/package_analysis.py --commander "Commander" --include "Card Name" [window flags]` (one card as `--include`, the filter and the comparison of decks that hold it) | as above |
| What do pod players bring? Each commander's combos, play rates, win conditions and shared combos | `scripts/threat_analysis.py --commander NAME [--commander NAME ...] [window flags] [--top N] [--refresh-combos] [--json] [--data DIR]` (give `--commander` 1 to 4 times) | Filter [exact]; Commander N: NAME sections [counted]; Shared combos [counted] |
| Field statistics and the snapshot check against a saved page | `scripts/topdeck_compare.py --commander NAME [--snapshot PATH] [--reference-entries N] [--reference-days N] [--since-days N] [--min-players N]` (text only) | snapshot span, entries, selection gap, comparison with the saved page |
| Dated commander histories from the archive, with an editable watchlist | `scripts/pulse_replay.py [--commander NAME] [--as-of UNIX] [--seed] [--add NAME] [--remove NAME] [--pause NAME] [--pin NAME] [--json] [--data DIR]` | named and complete counts, inclusion movement, variants; chat stays off |

Notes:
- `package_analysis.py` without `--include` or `--exclude` refuses a whole deck: name at least one card. With `--deck`,
  a deck's main-deck non-basic cards are the default include list, so a whole 99-card list usually matches no deck,
  and the report says so. Use `--include` for the card in question.
- `--any` shows a card's row without filtering.
- `threat_analysis.py` analyses each commander in its own field over the same window; a commander with no field data
  says so and the others still print.

## Rules and cards

| Question | Command | Prints |
|---|---|---|
| Oracle text, type, Commander legality and Scryfall rulings of named cards; numbered rules from the saved Comprehensive Rules | `scripts/card_rules.py CARD [CARD ...] [--rule NUMBER]... [--rules PATH] [--refresh] [--json]` | one section per card [exact]; Comprehensive Rules [exact] with the copy's effective date |

Notes:
- Rules text comes only from the saved copy (`data/rules/comprehensive-rules.txt` unless `--rules` says otherwise). If the
  copy is missing the script says so with its path; never quote a rule from memory.
- Each ruling line shows its date, or "date not saved" when the saved copy has none.
- `--refresh` asks Scryfall again for these cards' rulings (one request each, paced). Use it only when the owner asks.

## Data and page

| Question | Command | Notes |
|---|---|---|
| Start the local page | `scripts/serve.py [--snapshot PATH] [--port N] [--window-days N \| --since-days N \| --all-time]` | Long-running: start it only when the owner asks, and say the URL it prints. Binds 127.0.0.1. `--since-days` and `--window-days` name the same starting window. |
| Download tournament data | `scripts/topdeck_fetch.py [--days N] [--window-days N] [--out PATH]` | Rate-limited, needs the owner's key. Ask the owner before running it. Never print the key. |
| Enable, tick or inspect the 48-hour Pulse results refresh | `scripts/pulse.py enable\|tick\|status [--data DIR]` | A tick checks local deadlines only and contacts a feed when a batch is due. Missing credentials leave results stale. Never print a key. Ask the owner before enabling Pulse. |
| Scrape TopDeck and EDHTop16 into the tournament database | `scripts/scrape_tournaments.py [--database PATH] [--delay SECONDS] [--max-bytes N] [--by-day] [--since DATE] [--workers N] [--direct-workers N] [--proxy-delay SECONDS]` | `--by-day` writes the remaining days into `tournament-days/` and does not request TopDeck. `--workers` writes several days at once; requests to one host still start at least `--delay` seconds apart, and a day file has one writer. `--direct-workers` keeps that many workers off the proxy; the rest use `CEDH_PROXY_SERVER` and `--proxy-delay`. A page already stored is not fetched again. `--since` skips UTC days before that date. Does not call cedh.io or the TopDeck API. Ask the owner before running it. |
| Fill EDHTop16 tournaments the HTML crawl left missing | `scripts/fill_edh_gaps.py [--database PATH] [--since DATE] [--until DATE] [--workers N] [--delay SECONDS]` | Uses the persisted GraphQL API. Reads EDHTOP16_API_TOKEN from the environment and never prints it. A stored page is not requested again. One process writes each day file. Ask the owner before running it. |
| Pull per-entry top cuts onto stored standings | `scripts/pull_event_cuts.py [--database PATH] [--delay SECONDS] [--workers N]` | Reads stats.cedh.events. Matches the tournament id and each entry on standing plus wins, draws, and losses, then writes this database's player id into `cuts` with `top_cut` and `cut_known`. A top cut size of 0 stays out of conversion. A stored response is not requested again. Does not call TopDeck and does not read a token. |
| Audit the local tournament bundle | `scripts/audit_bundle.py [--snapshot PATH] [--json]` | Read-only counts of events, coverage, cut states and discrepancies. Does not use the network and does not print player names. |
| Stage, promote or roll back a local bundle | `scripts/import_bundle.py stage\|promote\|rollback --work DIR --live DIR [--source DIR] [--json]` | Owner-initiated local import. Validates a manifest, keeps the last good revision, and refuses a malformed stage. Does not use the network. |
| Archive TopDeck bracket and deck pages for one US Eastern year | `scripts/scrape_topdeck.py [--database PATH] [--workers N] [--direct-workers N] [--delay SECONDS] [--proxy-delay SECONDS]` | Skips a bracket or deck already stored from EDHTop16 and writes its own day files. Proxied workers need CEDH_PROXY_SERVER. A 403, 429, or Cloudflare challenge stops the crawl. Does not call the TopDeck API. Ask the owner before running it. |
| Saved primer for a deck | `scripts/primer.py DECK [window flags] [--refresh-combos] [--narrative PATH]` or `scripts/primer.py --deck-id ID [--version N] [...]` | Calculated sections regenerate on each run; narrative sections are shown marked STALE when the deck changed (a saved deck names the version). See `agents.md`. |
| Write a narrative section of a primer | `scripts/primer.py DECK --narrative PATH --set-section TITLE --text-file PATH\|-` (also with `--deck-id ID`) | The builder agent's only write. Stamps the section with the deck's fingerprint and, for a saved deck, the version. |

| A picture of the numbers for the chat | `scripts/chart.py ratings\|composition\|curve DECK [window flags] [--json]` | inline SVG plus the text table twin; unknowns stay "n/a (reason)". Numbers come from the same report objects as the page. |
| The builder's pending suggestions for a saved deck | `scripts/suggest.py add DECK_ID --out CARD --in CARD --reason TEXT --author builder`; `list DECK_ID [--status pending\|applied\|dismissed\|stale]`; `show DECK_ID SUGGESTION_ID` | one line per suggestion: id, status, base version, out, in, author, reason. Adding one changes nothing about the deck. |

## Maintenance (not a deck question)

| Question | Command | Notes |
|---|---|---|
| Install the quality-gate tools | `scripts/setup_tools.py [--check] [--tools DIR]` | A developer tool: clones crapper, dryer and mutator into `.tools/` at pinned commits (needs github.com and pypi.org). `--check` only says whether each tool runs. |
| Watch a mutation gate run | `scripts/mutate_progress.py --mutator <mutator> [mutator flags] <file>...` | A developer tool for the quality gates; nothing a deck answer uses. Exits 0 when every mutant is killed. |
| Check the statistics by simulation | `scripts/lab_calibrate.py [--quick] [--json] [--profile]` | The calibration lab (plan 6b): a developer tool for checking our own statistics; nothing a deck answer quotes. |
| Preview the chart drawings in a browser | `scripts/chart_demo.py DECK [--out PATH]` | Writes an HTML file with the chart SVGs; a developer tool, not a chat answer. |

## Coverage check

Every script in `scripts/` appears in one of the tables above. A test checks that, and that each flag named here exists
in the script's `--help`.
