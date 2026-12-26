# Data: where numbers come from, how to cite them, when to refresh

## The saved data

| Data | Where | Recorded with it | Refreshed by |
|---|---|---|---|
| Tournament snapshot (TopDeck.gg records) | `data/topdeck/snapshot.jsonl.gz` | its date span, tournaments and players; the field report prints the window it used | `scripts/topdeck_fetch.py` (owner asks first) |
| Tournament database (scraped TopDeck and EDHTop16 pages, and the standings read from them) | `tournaments.duckdb` plus `tournament-days/*.duckdb` | the same span and counts; the credit line names the sites in the files | `scripts/scrape_tournaments.py --by-day` (owner asks first). Field scripts read every file when the data folder has no snapshot, including when `CEDH_BRAIN_DATA` names a folder that holds neither a snapshot nor its own `tournaments.duckdb` |
| Card data (Scryfall: Oracle text, type, legality, colour identity) | `data/cards/` (one record per name) | `retrieved_at` for each card, printed with card answers | the card store fetches missing cards on first use; `card_rules.py --refresh` for rulings |
| Scryfall rulings | `data/cards/rulings/` | `retrieved_at`; each ruling's date when Scryfall gives one | `scripts/card_rules.py CARD --refresh` (owner asks first) |
| Combos (Commander Spellbook) | `data/combos/` | the retrieval time of the combo answer | `--refresh-combos` on any script that uses combos |
| Comprehensive Rules copy | `data/rules/comprehensive-rules.txt` | the copy's "effective as of" date | the owner saves a new copy; never fetched by the scripts |
| Saved decks and versions (when the workspace is in use) | `data/decks/<id>/` | the version number and the time of each version | the owner, through the page or the scripts |
| Pending suggestions | `data/suggestions/<deck id>/` | author, time, base version | the builder agent, the owner on the page |

Credits to print with numbers (the scripts print them; keep them in the answer when you quote the numbers they
support): "Data provided by TopDeck.gg" for field numbers; "Card data from Scryfall" for card numbers; "Combos from
Commander Spellbook" for combo numbers; the deck list's own source (Moxfield, Archidekt or EDHTop16) for a deck.

## How to cite a number (the data line)

End every answer with one data line. Fill each part from the script output:

`Data: TopDeck.gg snapshot <first date> to <last date>, <N> tournaments; field window <window or all time>, filters <min
players or none>; card data <retrieved date>; deck <fingerprint or saved version>; rules copy effective <date>.`

- Leave out a part the answer did not use, but never invent one. If a part is unknown, write "n/a (reason)".
- For a deck with no saved version, cite its fingerprint (the primer and the workspace print it). For a saved deck, cite
  the version number.
- A comparison cites both decks. A pod threat answer cites each commander's field.
- Say when a number came from a live request made in this session, and when it came from a saved copy.

## Windows and filters

- The default field window is the last 180 days before the newest saved tournament (`--since-days 180`). `--all-time`
  uses every saved tournament. Name the window in the answer; a number under a different window is a different number.
- `--min-players N` keeps only tournaments of at least N players. Name it when used.
- The field report's `window:` line prints the first and last tournament dates it used, and the window asked for
  (for example `window: 2026-06-01 to 2026-12-01 (last 180 days, exact)`). Quote those dates, and say so when the
  dates are shorter than the window asked for.

## When data must be refreshed

- The snapshot is refreshed only when the owner asks, or when the owner says the field is stale. Check its newest date
  first (the field report prints it). A snapshot older than the question needs is not "wrong": say how old it is.
- Card data is fetched on first use. A card whose Oracle text changed, or a ruling that may be new, needs
  `card_rules.py --refresh` for that card, and only when the owner asks.
- Combos are cached by the deck's card list; a changed deck is asked again on first use.
  Use `--refresh-combos` only when a combo result looks wrong.

## Fetching tournament data (ask first)

`scripts/topdeck_fetch.py --days N [--window-days N] [--out PATH]` downloads TopDeck.gg records into the snapshot.

- The TopDeck key is `TOPDECK_API_KEY`: the environment variable if it is set, otherwise a line in
  `~/.config/cedh-brain/secrets.env`. Read it only inside the script. Never
  print, log or quote it.
- The API is rate-limited and sparse by design. `--window-days` is the days per request: the default is 14, the value
  the full-year download used; a 45-day window is the proven ceiling (60 returns HTTP 500).
- Ask the owner before running it, state the days you intend to fetch, and wait for a yes.

## Discretion

- External data is requested only through the scripts' cached, documented paths: Scryfall (card and rulings, paced,
  named client), Commander Spellbook (combos, cached), TopDeck.gg (the fetch script, owner-approved), and the deck links
  the owner gives. Do not open other sites, do not use private or logged-in routes, and do not scrape pages to fill a gap.
- A saved EDHTop16 page may be used only as a cross-check of a calculation the owner asked for, never as a source.
- Tests and examples never contact a site; use the saved copies in `tests/fixtures`.
