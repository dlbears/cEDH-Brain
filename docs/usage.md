# Using cedh brain

A local page for competitive Commander (cEDH) deck statistics. It works for any commander, solo or a partner pair.
Everything is computed on this computer from the tournament database (`tournaments.duckdb`) or, when the data folder
has one, from `topdeck/snapshot.jsonl.gz`. The only sites the page itself asks are Scryfall (card data) and Commander
Spellbook (combos), through a cache and at a polite pace.

## Start

Install first (`README.md`, "Install"). With `tournaments.duckdb` in the checkout, start the page:

```
uv run scripts/serve.py                   # prints http://127.0.0.1:8765 and the data credits
```

A `topdeck/snapshot.jsonl.gz` in the data folder is used instead of that database. `README.md`, "Tournament data",
says how to download one with a TopDeck.gg API key, and how to try the page on a small sample snapshot. Without
either file the server stops and says what is missing.

Audit the local bundle with `scripts/audit_bundle.py`. A replacement bundle is staged with
`scripts/import_bundle.py stage`, promoted only after the manifest matches, and rolled back from the last good
revision. These commands stay on this computer and do not call TopDeck or cedh.io.

Open the address in a browser. The server listens on 127.0.0.1 only, so nothing else on the network can reach it.

`scripts/serve.py` takes `--port`, `--snapshot FILE`, `--data DIR` (where decks, suggestions and caches are kept) and
`--window-days N` (the window the page starts with; the default is 180 days before the newest tournament).

## What is kept where

All under the data folder (`data/`, or `CEDH_BRAIN_DATA`):

| Folder | Holds |
| --- | --- |
| `topdeck/snapshot.jsonl.gz` | the saved tournaments, when this file is present; otherwise the page reads `tournaments.duckdb` |
| `cards/` | Scryfall answers, one file per card |
| `combos/` | Commander Spellbook answers, one file per request |
| `decks/<id>/` | your saved decks: one file per version, never rewritten |
| `suggestions/<id>/` | pending, applied, dismissed and stale suggestions |
| `rules/comprehensive-rules.txt` | the Comprehensive Rules text, saved by hand (`README.md`, "Comprehensive Rules") |

Your browser also keeps, for each deck you are editing, the changes you have not saved yet.

## The screens

**Decks.** Paste a Moxfield, Archidekt or EDHTop16 link, or a list as text (one card per line, `1 Sol Ring`, the
commander under a `// Commander` line), and choose *Show statistics*. That is a read-only preview: nothing is saved
until you choose *Save as my deck*. Your saved decks are listed below, and a lookup shows any commander in the snapshot.

**One deck.** The bar at the top says what every number is based on: the commander, the deck and its version, the
snapshot (tournaments, dates, when it was saved), the window and size filters, and a warning when the field is small.
The dashboard at the top of the page shows the commander's card image (a styled placeholder with a link to Scryfall
when the image is missing), the commander name with its colour icons, and eight figures in two rows — Decklist stats
(Deck Rating, Win Rate Δ, Conv. Δ, Cards Analyzed) and Commander stats (Meta Share, Cmdr Win Rate, Conv. Score, Total
Games) — with the window and size selectors underneath, which change the dashboard and every other number together.
Below it: cards by type with each card's play rate, rating word and win difference (long groups are shown twelve at a
time first); reference lists of the commander — complete tournament lists ordered by event size, then wins, not by
verified cut finishes — each of which can be opened read-only or compared with the list you are viewing; legality
warnings (warned, never blocked); card ratings; four insight groups; the known combos (in the
deck, one and two cards away, eight to a page, each card shown as a small picture you can click for its Oracle text and
rules in a side panel); the deck against its field (the middle half of the field's decks marked on each bar and on the
mana curve); mana, playable sources, opening hands, and an optional casting lab; and associations. The casting lab
runs seeded London-mulligan trials and on-curve estimates; exact opening-hand odds stay above it. Restricted sources
return n/a. Click any card for its image, Oracle text, rating line with
sample sizes, and use in the field. Every chart has the same numbers as a table beneath it. Press 1–5 to switch
screens and ? for the list of shortcuts.

**Edit** (saved decks only). Search a card (names already known on this computer, ordered by how many decks of this
commander play them), add, remove, swap, change copies, or move a card to another board. Legality warnings update with
each change. *Save version* needs a one-line note and makes a new version; earlier versions are kept and can be opened
read-only or returned to (which makes another new version). Unsaved changes stay in this browser until you save or
discard them. Saving is refused, with the reason, if the deck changed since the version you started from.

**Suggestions.** Cards the builder, the judge or you propose to take out or put in, each with its reason. A suggestion
never changes the deck until you press *Apply*, which saves a new version; *Dismiss* keeps the deck as it is. A suggestion
whose cards no longer fit the deck is marked stale with the reason.

**Replay.** Freeze a draft before a cutoff and score later events against last-list and popularity baselines. A pod overlay is separate from observed prevalence. Known lines with tagged interaction are plausible answers, not matchup odds. If the draft has no consistent advantage, the page keeps the comparison and does not promote a default recommendation.

**Draft.** Choose a commander and optional build. The page starts from one observed complete list, locks commanders, core and win lines, and fills flex slots from compatible observed packages. It abstains rather than invent cards or drop a lock. After a draft, two or three exclusive package swaps are shown with both cohorts, pilot overlap, raw and shrunk win differences, and a one-unit preview that does not save.

**Meta.** Browse commanders without importing a deck. Search a commander or pair, sort by share, samples, win rate or conversion, then open builds, cards and reference lists. Staple, flex and fringe bands are 75%+, 30–<75% and under 30%. Cut lift is P(card | cut) / P(card | missed cut).

**Package.** The decks of one commander that hold (and do not hold) some cards, against the rest of their field, with a
trend by 30-day slice, the best results, and other commanders that play the package.

**Threats.** One to four commanders of a pod, a tab for each: what their decks can win with, the combos they play, and
combos shared by more than one commander.

**Compare.** Two decks side by side. Either one can be a saved deck, a link, or a list pasted as text; an unsaved deck
shows as a read-only preview with no edit controls, and *Make an editable copy* (*Save as my deck*) saves it as your own
deck. The first slot is not limited to saved decks.

## Where the numbers come from, and what the labels mean

Each figure carries a label and its sample size:

- **exact**: a count of saved records (decks, cards, tournaments).
- **counted**: a count or share taken over the decks of the window.
- **estimate**: a rate or difference inferred from those decks. It comes with its sample (decks, games or players), and
  often an interval; on hover or in a card's panel you see the sample and the likely range.

Words are careful on purpose: a card or package is *associated with* better or worse results, never the cause of them.
A difference between two groups is shown only when each side has enough players.

**n/a (reason)** means the number is unknown, and the reason is written out: no decks in the field, too few games, a card
the card data does not know, or a site that did not answer. It never means zero.

## Themes, screens and shortcuts

The page follows the system's light or dark preference until you choose one with the moon/sun toggle in the top bar;
your choice is remembered. The layout works from a phone width upwards; long tables scroll inside their sections. The
top bar is on every screen with the deck context and the data behind the numbers.

## The same data from the command line

The page and the scripts share one library, so they agree: `scripts/deck_ratings.py`, `scripts/package_analysis.py`
(`--json`), `scripts/threat_analysis.py` and `scripts/deck_compare.py` print the same reports.


## Mutation runs with a progress bar

Install the mutator first with `uv run scripts/setup_tools.py` (see `docs/recon/2026-12-11-mutator-tool-setup.md`).
Then run mutation tests through the wrapper instead of calling the mutator directly:

```bash
.venv/bin/python scripts/mutate_progress.py src/cedh_brain/commanders.py --no-coverage --mutate-all
```

It first asks the mutator for the file's site total (`--scan`), then runs the mutator and shows one in-place line like
`[####------]  42% of 40 selected sites  17/40  killed 16, survived 1  elapsed 1m32s`, refreshed a few times a second (or once every 10 seconds when output is not a terminal). The percentage counts the sites selected for this run — every site under `--mutate-all --no-coverage`, but in a differential run only survivors and sites in changed functions — not the mutator's kill rate. Survivors are printed with their line numbers as they appear and repeated at the end. Several files give a bar per file plus an overall bar.

Exit codes are the mutator's own: `0` all killed, `2` baseline failed, `3` a mutant survived; any other code (a crashed or interrupted run) is returned as it is. If the site total cannot be determined, the bar shows counts without a percentage and says why.
