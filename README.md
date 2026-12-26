# cEDH Brain

A local, single-user tool for competitive Commander (cEDH, Magic: The Gathering) decks.

It loads a deck from a Moxfield, Archidekt or EDHTop16 link or from pasted text, and reports:

- legality warnings, composition, mana, opening-hand odds and combos for the deck;
- how decks of the same commander did in tournaments, and a rating for each card;
- package, pod-threat and deck-against-deck analyses.

You can use it three ways: command-line scripts (`scripts/`), a local web page with saved decks, versions and
suggestions (`scripts/serve.py`), and a chat skill with a judge and a builder agent (`.omp/`).

Every number is labelled exact, counted or estimate, with its sample size. A rating is an observation about
tournament decks ("associated with"), never a claim that a card causes a result.

## Requirements

- Python 3.12 or newer, on macOS or Linux (the deck store uses POSIX file locks).
- [uv](https://docs.astral.sh/uv/) for the environment.
- DuckDB is the one runtime dependency. It holds the tournament archive. Playwright, pytest and ruff are installed with the dev extra.

## Install

```bash
uv sync --extra dev                               # the package, pytest, Playwright and ruff, from uv.lock
uv run python -m playwright install chromium      # Chromium for the browser tests, about 130 MB, once
```

On Linux without Chromium's system libraries, use `uv run python -m playwright install --with-deps chromium`.

## Data

The tournament database `tournaments.duckdb` is in the repository: the pages scraped from TopDeck.gg and EDHTop16,
and the standings read from them. Everything else the tool downloads lives in the data folder: `data/` in the checkout
(git-ignored), or the folder named by the `CEDH_BRAIN_DATA` environment variable.

| Path in the data folder | What it is | How it gets there |
|---|---|---|
| `topdeck/snapshot.jsonl.gz` | tournament results from TopDeck.gg | `scripts/topdeck_fetch.py`, needs a key (below) |
| `cards/` | Scryfall card data and rulings, one file per card | fetched on first use, then cached |
| `combos/` | Commander Spellbook answers | fetched on first use, then cached |
| `decks/`, `suggestions/` | your saved decks, versions and suggestions | written by the page and by `scripts/suggest.py` |
| `rules/comprehensive-rules.txt` | the Magic Comprehensive Rules | Pulse rules watch, or a hand-saved copy (below) |

### Tournament data

Field scripts and `scripts/serve.py` read `tournaments.duckdb` and every file in `tournament-days/` when the data
folder has no `topdeck/snapshot.jsonl.gz`. A snapshot file in the data folder is used instead, which
is how the sample fixture and `scripts/topdeck_fetch.py` stay separate from the scraped database. If
`CEDH_BRAIN_DATA` names a folder with neither that snapshot nor its own `tournaments.duckdb`, and `--snapshot` is
not passed, the committed database is used. Without a snapshot and without that database the field scripts and the
server stop with a message that says what is missing. The deck report
(`scripts/deck_report.py`) and the rules lookup work without tournament data.

Refresh the database with one page at a time. A page already in the file is not requested again. The crawl stops
before the file reaches GitHub's 100 MB limit.

```bash
uv run scripts/scrape_tournaments.py
```

The scraper does not call cedh.io and does not use a TopDeck API key. TopDeck bracket and deck pages answered
HTTP 403 from this network, so the standings in the file come from EDHTop16.

The TopDeck API download is still available when you have a key. It writes `topdeck/snapshot.jsonl.gz`, which the
field scripts prefer over the database:

1. Get a TopDeck.gg API key. It is free, from `topdeck.gg/developers`.
2. Save it where the tool can read it, outside the repository. Either add this line to
   `~/.config/cedh-brain/secrets.env`:

   ```
   TOPDECK_API_KEY=<your key>
   ```

   or set the `TOPDECK_API_KEY` environment variable. The key is never printed and never committed.
3. Download the snapshot:

   ```bash
   uv run scripts/topdeck_fetch.py              # one year; about 40 minutes and about 150 MB
   uv run scripts/topdeck_fetch.py --days 30    # a shorter first download
   ```

   The download is paced at one request every 13 seconds, 14 days of tournaments per request. Run it again now and
   then; it adds tournaments it has not saved yet.

### Trying the tool without a key

`tests/fixtures/field/kinnan-sample.jsonl.gz` is a small real sample: 289 Kinnan, Bonder Prodigy decks from 283
tournaments (June to December 2026). It covers one commander only, so use it to try the tool, not to draw conclusions.
Keep it in a data folder of its own so it is never mistaken for the full snapshot:

```bash
export CEDH_BRAIN_DATA=/tmp/cedh-sample
mkdir -p "$CEDH_BRAIN_DATA/topdeck"
cp tests/fixtures/field/kinnan-sample.jsonl.gz "$CEDH_BRAIN_DATA/topdeck/snapshot.jsonl.gz"

uv run scripts/topdeck_compare.py --commander "Kinnan, Bonder Prodigy"
uv run scripts/package_analysis.py --commander "Kinnan, Bonder Prodigy" --include "Sol Ring"
uv run scripts/serve.py                         # then open http://127.0.0.1:8765
```

The first deck you load asks Scryfall for its cards (two paced requests for 100 cards) and Commander Spellbook for
its combos (one request). Both answers are cached.

### Comprehensive Rules

The judge agent and `scripts/card_rules.py --rule NUMBER` quote rules from a saved copy at
`rules/comprehensive-rules.txt` in the data folder. Pulse can refresh that copy from the official Wizards TXT
after a validated HTTPS redirect; a truncated or failed download keeps the last good dated copy. You can still
download the TXT version from `magic.wizards.com/en/rules` and save it there by hand. Without a copy, a rule
lookup prints `n/a` with the reason; card text and rulings still work.

## Run

Run every script from the checkout root. Each one has `--help`.

```bash
uv run scripts/deck_report.py DECK              # one deck: legality, composition, mana, hands, combos, profile
uv run scripts/deck_ratings.py DECK             # the deck against its commander's field, with card ratings
uv run scripts/deck_compare.py DECK DECK        # two decks of one commander
uv run scripts/package_analysis.py --commander NAME --include CARD
uv run scripts/threat_analysis.py --commander NAME [--commander NAME ...]
uv run scripts/card_rules.py CARD [--rule NUMBER]
uv run scripts/serve.py                         # the local page, on 127.0.0.1:8765 only
uv run scripts/pulse_replay.py                  # commander histories from the archive; chat stays off
```

`DECK` is a Moxfield, Archidekt or EDHTop16 link, a path to a text file, or `-` for text on standard input. In a text
list, put the commander under a `// Commander` line:

```text
// Commander
1 Kinnan, Bonder Prodigy
// Main
1 Sol Ring
```

Field scripts take `--since-days N` (default 180, counted back from the newest saved tournament) or `--all-time`, and
`--min-players N`. Most scripts take `--json`.

More:

- [docs/usage.md](docs/usage.md): the page, screen by screen, and what the labels mean.
- [.omp/skills/cedh-brain/references/routing.md](.omp/skills/cedh-brain/references/routing.md): every script, with
  its flags and what it prints.
- [docs/superpowers/specs/2026-12-09-cedh-brain-design.md](docs/superpowers/specs/2026-12-09-cedh-brain-design.md):
  the design.
- [Commander intelligence plan](docs/commander-intelligence.plan.md): commander histories, discussion
  search and optional saved-deck comparisons. Local archive replay is available with
  `uv run scripts/pulse_replay.py`. Result refresh, rules watch and fixture retrieval from Wave 1
  are in this tree; later stages in that plan are not enabled.
- [Pulse result feeds](docs/pulse-feeds.md): the 48-hour TopDeck and EDHTop16 refresh, and what each adapter may use.

## Test and lint

```bash
uv run pytest               # the whole suite, about five minutes, browser tests included
uv run ruff check .         # lint
```

- The tests never use the network. Every outside answer is a saved copy under `tests/fixtures/`.
- The browser tests need Chromium (see Install). When it is missing they fail with the install command; they never
  skip.
- `.github/workflows/tests.yml` runs the lint and the whole suite on every pull request and on pushes to `main`.

### Quality gates

The project was built test-first with three extra gates (`.omp/skills/ub-mode/SKILL.md`). The tools are not Python
packages on PyPI; one script installs them into the git-ignored `.tools/` at pinned versions:

```bash
uv run scripts/setup_tools.py                   # needs git, github.com and pypi.org

.tools/crapper/crapper --no-coverage --threshold 10 src/cedh_brain scripts     # complexity: no function at 10 or above
.tools/dryer/dryer --threshold 0.8 src/cedh_brain scripts                       # duplication
uv run scripts/mutate_progress.py --no-coverage --mutate-all src/cedh_brain/cli.py   # mutation testing, one file
```

Details, and why the tools' tree-sitter packages are pinned, are in
[docs/recon/2026-12-11-mutator-tool-setup.md](docs/recon/2026-12-11-mutator-tool-setup.md).

## Discretion policy

The tool is a polite guest on other people's sites. Anyone working on it, person or agent, keeps to these rules:

- **Documented sources only.** TopDeck.gg and EDHTop16 (tournaments; the database is scraped from their pages),
  Scryfall (cards, rulings, Commander banned search, manifest and Oracle Cards/Rulings bulk), Commander Spellbook
  (combos, and reading Moxfield and Archidekt links), the public Bluesky author feed for Magic official posts, and
  the Wizards-hosted Comprehensive Rules TXT reached through Academy Ruins `/link/cr`. EDHTop16 decklist pages are
  also read one at a time when you paste their link. Official Wizards announcement pages are linked, not crawled.
- **Pulse result refresh.** When Pulse is enabled, the same TopDeck.gg API key may discover completed EDH events
  and fetch public lists on a 48-hour batch. EDHTop16 is used only through the existing approved bearer path, to
  reconcile known tournament IDs and missing lists. Permitted use is public event data for local commander
  histories, with visible TopDeck.gg credit. Pulse does not scrape pages, open a staff view, store contact or
  Discord identifiers, or match players across events. Details: [Pulse result feeds](docs/pulse-feeds.md).
- **Pulse page, query and optional MCP.** The local `#/pulse` screen and `GET /api/pulse` read dated commander
  timelines from the archive and any successful Pulse revision. `POST /api/pulse/query` routes exact counts,
  cited text, comparisons and multi-hop views. Opening the page is not a network trigger. Optional MCP tools
  `search_evidence` and `commander_profile` stay off until enabled, default to public evidence, and never take
  caller-supplied scopes, files or exports. Hosted extraction still requires compatible retention and included
  quota; there is no paid fallback.
- **Never call cedh.io.** Its numbers were used as a reference from pages saved by hand; the tool does not request
  anything from it.
- **Sparse, read-only requests at human volume.** Scryfall requests are at least 0.25 seconds apart and batched 75
  cards at a time. Pulse card watch is stricter: search and collection stay at most two requests a second, and the
  manifest stays at most ten requests a minute. TopDeck.gg API requests are 13 seconds apart. The tournament scraper
  requests one page at a time and waits two seconds, and a page already in the database is not asked for again.
  Answers are cached, and a cached answer is not asked for again unless you pass a refresh flag.
- **A named client and visible credit.** Every request carries the user agent `cedh-brain/0.1 (local personal deck
  tool)`, and every report credits its sources.
- **No login-gated or quota-limited feature is automated.**
- **The TopDeck.gg download runs only with the owner's key and say-so.**
- **Local only.** The server listens on 127.0.0.1. Your decks, the snapshot and the key stay on your computer.

Card, combo and TopDeck API requests go through `cedh_brain.fetch.fetch`. New code that needs a site takes that
function as an argument. The tournament scraper is the exception: it uses Playwright, one page at a time, and stores
each page in the database. Nothing calls cedh.io.

## Layout

| Path | Holds |
|---|---|
| `src/cedh_brain/` | the library: importers, card store, deck statistics, field analyses, saved decks, the local server and page |
| `scripts/` | the command-line entry points, including `scripts/pulse.py` for the 48-hour results tick |
| `tests/` | the test suite and its fixtures |
| `docs/` | the user guide, the design, the build plans and the notes from live checks |
| `.omp/` | the chat skill and the judge and builder agents |

The plans and notes under `docs/superpowers/plans/` and `docs/recon/` are a record of how the project was built in
December 2026 and are kept as written. The ones that describe the repository as it was then (its earlier branch
name, a local-only repository, paths on the first author's computer, a script that was later replaced) open with a
note saying what has changed since.
