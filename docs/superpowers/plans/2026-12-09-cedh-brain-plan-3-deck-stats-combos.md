# cEDH brain, plan 3: EDHTop16 import, deck statistics and combos

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> **For agentic workers:** use superpowers:subagent-driven-development. Follow ub-mode (`.omp/skills/ub-mode/SKILL.md`): the failing test comes first, then the smallest change. Steps use checkbox syntax.

**Goal:** load a deck from an EDHTop16 decklist link, then compute deck statistics from the card list (exact), counted statistics with their conditions shown, and combos from Commander Spellbook, for any deck the owner imports or builds. Spec sections 5, 6, 7 (deck parts), 8 (combo part), build order steps 4 and 5.

**Not in this plan:** field statistics (done in plan 2), card ratings, correlations and insight groups (plan 4), saved decks with versions and the editing page (plan 5), skill and agents (plan 6).

**How this plan differs from plans 1 and 2:** it fixes behaviour, rules, interfaces and expected numbers, and leaves the code and the exact tests to the implementer under ub-mode. Every rule that decides a number is written here so a reviewer can check the code against it. Where a task says "expected", the number is fixed; do not bend a test to match the code.

## Standing constraints (from the spec, all tasks)

- Python 3.12+, standard library only. Tests never contact a site; they use saved responses under `tests/fixtures/`.
- Every number a function returns is either **exact** (follows from the card list) or an **estimate** (rests on stated assumptions). Each result object carries `basis` (`"exact"` or `"estimate"`), and an estimate carries `reasons` (text) and `confidence` (`"low"`, `"medium"`).
- A field a source cannot supply is `None`, never defaulted to zero.
- Card facts come from Scryfall data through `CardStore` (plan 1). A card Scryfall does not know is reported in `missing`, never guessed.
- Works for any deck: Kinnan is only the first test case. Nothing may mention a commander by name outside tests.
- Quality gates run on `src/cedh_brain` and `scripts` at the end: crapper (no function at 10 or above), dryer (no duplicates), mutator on the files each task names (every mutant killed). `.tools/` exists on `master` with the language pack pinned to `tree-sitter-language-pack==1.5.0` in each tool's venv; mutator needs `--no-coverage`.
- Credits shown wherever data appears: Scryfall, Commander Spellbook, EDHTop16 (for imported lists).

## Real data already saved (do not refetch)

| File | What it is |
|---|---|
| `tests/fixtures/edhtop16/decklist-sisay.html` | Real EDHTop16 decklist page for `https://edhtop16.com/tournament/mana-masters-winter-2026/decklist/1N4T28IVAAM7AP2SFVI1ceizYt73` (Sisay, Weatherlight Captain; 99 main cards in the page data; one entry in a 134-player event, place 125, record 0-5-0). |
| `tests/fixtures/spellbook/find-my-combos-kinnan.json` | Real `POST /find-my-combos` response for the Kinnan list in `tests/fixtures/spellbook/kinnan-decklist.txt`, trimmed to the 15 `included` combos and the first 3 of each other list. |
| `tests/fixtures/scryfall/*.json` | 7 real Scryfall card responses from plan 1 (Boseiju, Esika, Folk Hero, Seven Dwarves, Shorikai, Thrasios, Wilson). |

### EDHTop16 decklist page facts (read from the saved page)

- The page is server-rendered HTML. It contains one `<script>` whose text begins `window.__router_ops = ` with JSON-like page data, and the same facts as visible text.
- In the page data the key `"decklistItems":[...]` holds the 99 main cards: each item has `count`, `spice`, `commanderPlayRate` and `card` with `name`, `type`, `manaCost`, `colors`, `colorId`, `id`, `imageUrls`.
- The commander is under `"commander":{"name":..., "cards":[{"name":...,"type":...}, ...]}`, a list so partners appear together. Entry facts sit beside it: `standing`, `wins`, `losses`, `draws`, `player{name}`, `tournament{name}`, and `"decklist":"<topdeck.gg deck url>"`.
- JSON strings use `\u002F` for `/` (standard JSON escapes; `json.loads` handles them). The visible text is HTML-escaped (`&#x27;`); the page data is not.
- Double-faced names arrive as `Front // Back`.

### Commander Spellbook `find-my-combos` facts (read from the saved response)

- Request: `POST https://backend.commanderspellbook.com/find-my-combos`, JSON `{"commanders":[{"card":NAME,"quantity":1}],"main":[{"card":NAME,"quantity":N}]}`, headers `User-Agent` (ours), `Accept` and `Content-Type` JSON.
- Response: `{"count","next","previous","results"}` where `results` has `identity`, `included`, `includedByChangingCommanders`, `almostIncluded`, `almostIncludedByAddingColors`, `almostIncludedByChangingCommanders`, `almostIncludedByAddingColorsAndChangingCommanders`. Each is a list of variants.
- A variant has `id` (for example `129-4131`), `status`, `identity`, `popularity`, `bracketTag` (letters such as `R`, `S`, `O`, `E`), `description` (the steps, text), `easyPrerequisites`, `notablePrerequisites`, `manaNeeded`, `manaValueNeeded`, `uses` (list of `{card{name,typeLine,oracleId,...},quantity,zoneLocations,...}`), `requires` (list of template requirements), `produces` (list of `{feature{id,name,uncountable},quantity}`), `includes`, `legalities`, `prices`, `variantCount`.
- In the saved Kinnan response all 15 included combos have `status` `OK`. Two of them are three-card combos with a Pili-Pala; two use "Freed from the Real" or "Pemmin's Aura" with Kinnan and have long `easyPrerequisites`.

---

## File map

| Path | Responsibility |
|---|---|
| `src/cedh_brain/importers/edhtop16.py` | Parse an EDHTop16 decklist page into a `Deck`. |
| `src/cedh_brain/importers/load.py` | `load_deck(source)`: route a link or pasted text to the right importer. |
| `src/cedh_brain/cards/store.py` | Modify: `CardData` gains `produced_mana`, `layout`, `front_type_line`, `front_mana_cost`. |
| `src/cedh_brain/cards/resolve.py` | `resolve_deck`: a deck with every card's data attached. |
| `src/cedh_brain/deckstats/composition.py` | Card types, mana value, mana curve (exact). |
| `src/cedh_brain/deckstats/mana.py` | Colored pips against mana sources (exact). |
| `src/cedh_brain/deckstats/hands.py` | Opening-hand odds and early color access (exact). |
| `src/cedh_brain/deckstats/tags.py` | Interaction, ramp, card draw, free spells (counted, with conditions shown). |
| `src/cedh_brain/combos.py` | Commander Spellbook combos, cached; deck-to-deck combo comparison. |
| `src/cedh_brain/deckstats/profile.py` | Combo speed and play style (estimates with reasons). |
| `src/cedh_brain/deckstats/report.py` | One report object for a deck, every number labelled. |
| `scripts/deck_report.py` | Print a report for a link, a file or pasted text. |

---

### Task 1: EDHTop16 importer and one entry point for every source

**Files:** `src/cedh_brain/importers/edhtop16.py`, `src/cedh_brain/importers/load.py`, `tests/test_import_edhtop16.py`, `tests/test_load.py`.

**Interfaces:**
- `parse_decklist_page(html: str, url: str) -> Deck`
- `import_decklist_page(url: str, fetch=default_fetch) -> Deck` (one GET, our `User-Agent`, `Accept: text/html`; errors become `ImportFailed` with the same wording style as `import_deck_url`)
- `load_deck(source: str, fetch=default_fetch) -> Deck`

**Rules:**
1. Read the page data by locating `"decklistItems":[`, then the matching bracket, then `json.loads`. Do not use a regular expression over card names. Commander names come from `"commander":{"name":...,"cards":[...]}`: take the names from `cards` in order; if `cards` is missing fall back to `name`.
2. Each item becomes `CardEntry(name=card.name, quantity=count, board="main", tags=None)`. Commanders become `CardEntry(name, 1, "commander", tags=None)`. `Deck.importer="edhtop16"`, `Deck.source_url=url`.
3. If the page has no `decklistItems` or the commander is missing, raise `ImportFailed`; never return a partial deck. If the parsed quantity total plus commanders is not 100, keep the deck and add a warning `"EDHTop16 list has N cards, expected 100"` (exact count in the text).
4. `load_deck` routing: a string starting with `http` is a link. Host `edhtop16.com` with path `/tournament/<slug>/decklist/<id>` uses the EDHTop16 importer. Hosts `moxfield.com` and `archidekt.com` (with or without `www.`) use the Commander Spellbook link importer. Any other link raises `ImportFailed("unsupported link: ...")`. Anything else is pasted text and goes to `parse_decklist`. The routing function must not fetch anything for text.

**Tests (fail first), using `tests/fixtures/edhtop16/decklist-sisay.html`:**
- Parsed deck has commander `Sisay, Weatherlight Captain`, 99 main quantity, importer `edhtop16`, the given URL, no warnings. `Esika, God of the Tree // The Prismatic Bridge` is present under that exact name.
- A page with the `decklistItems` array removed raises `ImportFailed`.
- A page whose items total 98 cards gives the exact warning text.
- `import_decklist_page` calls the injected fetcher once with the URL and the project `User-Agent`; a fetcher raising `HTTPError(404)` becomes `ImportFailed` naming 404.
- `load_deck` routes: EDHTop16 link to the EDHTop16 importer, a Moxfield link and an Archidekt link to the Spellbook importer (inject recording fetchers), a Scryfall link raises `ImportFailed`, plain text parses with `parse_decklist` and calls no fetcher at all.

**Commit message:** "Import decks from EDHTop16 decklist pages and route every link or pasted list through one entry point. Proven with a saved real page."

---

### Task 2: Card data the statistics need

**Files:** modify `src/cedh_brain/cards/store.py`; create `src/cedh_brain/cards/resolve.py`; tests `tests/test_card_store.py` (extend), `tests/test_resolve.py`.

**Interfaces:**
- `CardData` gains: `produced_mana: tuple[str, ...]` (Scryfall `produced_mana`, `()` when absent; all faces' values combined for double-faced cards), `layout: str`, `front_type_line: str`, `front_mana_cost: str`. Existing fields and `from_scryfall` behaviour are unchanged; existing caches keep working because the cache stores the raw Scryfall record.
- `ResolvedCard` frozen dataclass: `entry: CardEntry`, `data: CardData | None`.
- `ResolvedDeck` frozen dataclass: `deck: Deck`, `commanders: tuple[ResolvedCard, ...]`, `cards: tuple[ResolvedCard, ...]`, property `missing -> tuple[str, ...]` (names with `data is None`).
- `resolve_deck(deck: Deck, store: CardStore) -> ResolvedDeck`

**Rules:** `front_type_line` and `front_mana_cost` are the front face's own values when `card_faces` exists, else the card's. A double-faced card is treated by its front face everywhere in plan 3 (type, mana value, pips) except mana production, where every face counts (a land on the back of a modal card is flagged by `layout == "modal_dfc"` but is not counted as a land in hand odds).

**Tests:** parse the existing real fixtures: Esika (double-faced; check `front_type_line`, `front_mana_cost`, `produced_mana` contains `G` from the front), Boseiju (land, produces `G` among others? read the fixture and assert what it holds), Thrasios (partner, check `layout`). `resolve_deck` with a fake store that returns `None` for one name reports it in `missing`.

**Commit message:** "Carry mana production and front-face facts on card data, and resolve a whole deck against the card store."

---

### Task 3: Card types, mana value and mana curve (exact)

**Files:** `src/cedh_brain/deckstats/__init__.py`, `composition.py`, `tests/test_deckstats_composition.py`.

**Interfaces:** `mana_value(mana_cost: str) -> int`; `card_types(type_line: str) -> tuple[str, ...]`; `composition(deck: ResolvedDeck) -> Composition` with `types: dict[str, int]`, `curve: dict[int, int]`, `curve_overflow_from: int = 7`, `average_mana_value: float | None`, `lands: int`, `nonlands: int`, `basis="exact"`, `missing: tuple[str, ...]`.

**Rules:**
1. `mana_value` parses braces: a number adds itself, `X`/`Y`/`Z` add 0, any other symbol (colored, hybrid like `{W/U}`, two-generic hybrid `{2/W}` counts 2? no: count each symbol as 1 except a number and `X`), phyrexian `{G/P}` counts 1, snow `{S}` counts 1. `{2/W}` is the only symbol whose value is its number (2). An empty cost is 0.
2. `card_types` takes the part of the front-face type line before `—`, splits on spaces, and keeps the words in `{Artifact, Battle, Creature, Enchantment, Instant, Land, Planeswalker, Sorcery, Kindred}` (ignore `Legendary`, `Basic`, `Snow`, `Tribal`).
3. Counting: a card with several types counts once in each (an Artifact Creature counts as both). Quantities multiply. `types` includes every type present. The commanders are excluded from `types`, `curve` and the averages and reported by `commander_values: dict[str, int]` (name to mana value).
4. Curve: nonland cards by `mana_value` of the front face, quantities counted; values at or above 7 go into key `7` ("7 or more"). Lands (any card whose front type includes `Land`) are excluded from the curve and the average. Average mana value is over nonland main-deck cards, `None` when there are none.
5. Cards in `missing` are excluded from every count and listed.

**Tests (fail first):** `mana_value("{2}{U}{U}") == 4`, `"{X}{R}"== 1`, `"{W/U}{W/U}" == 2`, `"{2/W}{G}" == 3`, `"{G/P}" == 1`, `"" == 0`. `card_types("Artifact Creature — Human Soldier") == ("Artifact","Creature")`, `"Legendary Land"` gives `("Land",)`, `"Land — Swamp Forest"` gives `("Land",)`. A hand-built resolved deck of 6 cards (given in the test) gives the exact curve and average; a card with quantity 2 counts twice; a missing card is excluded and listed; the commander is outside the curve.

**Commit message:** "Count card types and the mana curve from the card list, with the commander kept apart. Exact."

---

### Task 4: Colored pips against mana sources (exact)

**Files:** `src/cedh_brain/deckstats/mana.py`, `tests/test_deckstats_mana.py`.

**Interfaces:** `pips(mana_cost: str) -> dict[str, int]`; `mana_analysis(deck: ResolvedDeck) -> ManaAnalysis` with `pips: dict[str, int]` (keys `W U B R G`), `pip_share: dict[str, float | None]`, `land_sources: dict[str, int]`, `all_sources: dict[str, int]`, `source_share: dict[str, float | None]` (share of `all_sources`, see rule 4), `free_spell_pips: dict[str, int]`, `basis="exact"`, `missing`.

**Rules:**
1. `pips`: each `{W}`, `{U}`, `{B}`, `{R}`, `{G}` is one pip of that color; phyrexian `{G/P}` is one pip of that color; a hybrid `{W/U}` is one pip for each of its colors and the card is listed under `hybrid_cards` so the doubled count is visible; `{2/W}` is one pip of `W`; colorless `{C}`, generic and `X` give none.
2. Deck pips: nonland main-deck cards, front face, by quantity. The commander's pips are reported separately (`commander_pips`) and not added.
3. `land_sources[color]` is the quantity of land cards (front type includes `Land`) whose `produced_mana` contains the color. `all_sources[color]` adds nonland main-deck cards whose `produced_mana` contains it (rocks, dorks, Treasure makers are included only if Scryfall lists produced mana on the card).
4. `pip_share[c] = pips[c] / sum(pips)`; `source_share[c] = all_sources[c] / sum(all_sources over the five colors)`; both `None` when the denominator is 0. These are the two figures the owner compares ("blue is 59% of pips but 38% of production").
5. `free_spell_pips`: pips on cards the tags module (Task 6) marks as free or conditionally free. Task 4 defines the field and fills it as `{}` until Task 6 exists; Task 6 then fills it and its tests pin it. Do not duplicate the free-spell rule here.
6. Basic lands whose Scryfall `produced_mana` is present count; a land without `produced_mana` (Scryfall omits it for some) counts for nothing and its name is listed in `lands_without_production` (an exact fact about the data, not a guess).

**Tests (fail first):** `pips("{1}{U}{U}") == {"U": 2}`; `pips("{W/U}") == {"W":1,"U":1}`; `pips("{G/P}{G}") == {"G":2}`; `pips("{2/W}") == {"W":1}`. A hand-built deck: 3 islands, 2 forests, a Birds of Paradise-like creature producing `WUBRG` (cost `{G}`), a `{1}{U}{U}` instant and a `{G}{G}` sorcery: expected pip and source counts written in the test. A land with no `produced_mana` lands in `lands_without_production`. All shares are `None` for an empty deck.

**Commit message:** "Compare colored pips with mana sources per color, counting hybrid and phyrexian symbols by a written rule. Exact."

---

### Task 5: Opening-hand odds and early color access (exact)

**Files:** `src/cedh_brain/deckstats/hands.py`, `tests/test_deckstats_hands.py`.

**Interfaces:** `hypergeom_at_least_one(population: int, successes: int, draws: int) -> float`; `land_count_distribution(lands: int, library: int = 99, hand: int = 7) -> dict[int, float]`; `keepable_chance(lands: int, other_sources: int, library: int = 99, hand: int = 7, min_sources: int = 2, max_lands: int = 5) -> float`; `color_access(deck: ResolvedDeck, color: str, turn: int, on_the_play: bool) -> ColorAccess`; `hand_odds(deck: ResolvedDeck) -> HandOdds`. Results carry `basis="exact"`, the rule text, and the counts they used.

**Rules:**
1. The library is the main deck as a count of cards: `main_count = 99` for a normal deck (the commanders are in the command zone and are not drawn). Use the real main-deck card count (`sum quantities of cards`), not a constant.
2. A "land" is a main-deck card whose front type includes `Land`. "Other sources" are nonland main-deck cards with non-empty `produced_mana`. A modal double-faced card with a land back is a nonland (front face) and is counted among other sources only if its front face produces mana; this rule is stated in the result.
3. `land_count_distribution` is the hypergeometric distribution over the number of lands in a 7-card hand, returned for 0 through 7 (all probabilities, summing to 1 within `1e-9`). The report shows 0, 1, 2, 3 and "4 or more".
4. `keepable_chance` sums, over every split of the hand into lands `l`, other sources `s` and the rest, the multivariate hypergeometric probability of splits where `l <= max_lands` and `l + s >= min_sources`. Stated in words in the result: "a hand is keepable if it has at least 2 mana sources (lands or other mana cards) and at most 5 lands".
5. `color_access(deck, color, turn, on_the_play)`: cards seen = 7 + draws, where draws = `turn - 1` on the play and `turn` on the draw, never below 0. Probability of at least one main-deck card whose `produced_mana` contains the color is `1 - C(N - m, n) / C(N, n)` where `m` counts lands and other sources of that color separately and in total (`land_sources`, `all_sources`). Report both probabilities. `turn` is at least 1.
6. Result objects state `library`, `hand`, `lands`, `other_sources` so the numbers can be checked by hand.

**Tests (fail first), all values checked by hand and written in the tests:**
- `hypergeom_at_least_one(99, 0, 7) == 0.0`; `(99, 99, 7) == 1.0`; `(10, 5, 2)` equals `1 - 10/45 = 0.7777...` (exact).
- `land_count_distribution(36, 99, 7)` sums to 1; its value at 3 equals `C(36,3)*C(63,4)/C(99,7)` computed in the test with `math.comb`.
- `keepable_chance` with `lands=0, other_sources=0` is `0.0`; with `lands=99, other_sources=0` and `max_lands=7` is `1.0`; one mixed case computed with `math.comb` in the test.
- `color_access` on the play, turn 1 sees 7 cards, on the draw turn 1 sees 8; turn 3 on the play sees 9.

**Commit message:** "Compute opening-hand land odds, a stated keepable-hand rule and early color access with exact hypergeometric formulas."

---

### Task 6: Interaction, ramp, card draw and free spells (counted, conditions shown)

**Files:** `src/cedh_brain/deckstats/tags.py`, `tests/test_deckstats_tags.py`, fixtures `tests/fixtures/scryfall/<slug>.json` for the cards named below.

**Fixture step first:** fetch these cards once through `CardStore` (a throwaway script, named User-Agent, about 0.1 s apart, about 14 requests) and save each raw response as `tests/fixtures/scryfall/<slug>.json`: Counterspell, Swords to Plowshares, Force of Will, Deflecting Swat, Fierce Guardianship, Pact of Negation, Snuff Out, Mental Misstep, Flusterstorm, Sol Ring, Mana Vault, Birds of Paradise, Rampant Growth, Rhystic Study, Brainstorm, Mishra's Bauble, Mox Diamond. Delete the throwaway script after saving. Commit the fixtures with the task.

**Interfaces:** `Tag` frozen dataclass: `category: str`, `evidence: str`, `condition: str | None`; `tag_card(card: CardData) -> tuple[Tag, ...]`; `tag_summary(deck: ResolvedDeck) -> TagSummary` with `counts: dict[str, int]`, `cards: dict[str, tuple[str, ...]]` (category to names), `free: dict[str, tuple[str, ...]]` keys `always`, `conditional`, `conditions: dict[str, str]` (card to the condition text), `basis="counted"`, `rules: dict[str, str]` (category to the written rule), `missing`.

**Categories and rules (a rule fires on the oracle text, case-insensitive; `evidence` is the matched sentence or clause, quoted):**
- `counterspell`: text contains `counter target` or `counter that spell` or `counter all` or `counter it`.
- `removal`: text contains `destroy target`, `exile target`, `return target ... to its owner's hand`, `target creature gets -X/-X`, `deals ... damage to target`, or `destroy all`/`exile all` (the sweeper flag `sweeper=True` is added to the condition text as "affects all"). A card whose only target is its own controller's permanent (text `target ... you control`) is not removal.
- `ramp`: a nonland card with non-empty `produced_mana`, or oracle text containing `search your library for a basic land`, `search your library for a land`, `put ... land ... onto the battlefield`, or `add {`. Lands are never ramp.
- `draw`: oracle text containing `draw a card`, `draw two cards`, `draw three cards`, `draw x cards`, or `draws a card` (the opponent's draw is excluded when the text says `target player draws` or `target opponent draws`).
- `free`: split into two sets. **Always castable for free:** nonland card with mana cost `{0}` or an empty cost that is not a land and not a token; the evidence is the cost. Pact of Negation is `{0}` but its upkeep cost is stated in the condition text ("pay {3}{U}{U} next upkeep or lose"): it stays in the always set with that condition text shown. **Conditionally free:** text contains `without paying its mana cost` or `rather than pay this spell's mana cost` or `rather than pay its mana cost`; the condition is the full sentence that contains the phrase (for example "You may exile a blue card from your hand rather than pay this spell's mana cost").
- A card can have several tags (Force of Will is both `counterspell` and conditionally `free`).
- Deck-level `free` counts are of cards, by quantity.

**Rules to state in the summary text:** these are counts by oracle-text rules, so a card can be miscounted when its text is unusual; every count lists the cards behind it so the owner can inspect them. The category rules are shown in the report. This is why the basis is "counted" and not "exact".

**Tests (fail first), with the real fixtures:** Counterspell: `counterspell`. Swords to Plowshares: `removal`, not free. Force of Will: `counterspell` and conditionally free, condition contains "exile a blue card from your hand". Deflecting Swat: conditionally free with condition containing "commander". Fierce Guardianship: conditionally free with "commander". Pact of Negation: always free with the upkeep note. Snuff Out: conditionally free with "pay 4 life". Mental Misstep: its `{1/P}`-style cost does not count as free unless the text says so (assert what the fixture's text yields; record in the test why). Sol Ring, Mana Vault, Birds of Paradise, Rampant Growth, Mox Diamond: `ramp`. Rhystic Study, Brainstorm: `draw`. Mishra's Bauble: always free by cost. A land with `produced_mana` is not `ramp`. `tag_summary` on a 5-card hand-built resolved deck gives the expected counts.

Also, fill `ManaAnalysis.free_spell_pips` (Task 4 rule 5): the pips on cards tagged `free` (either set). Add a test with Force of Will: `free_spell_pips == {"U": 2}` for one copy (its printed cost `{3}{U}{U}`).

**Commit message:** "Count interaction, ramp, card draw and free spells by written oracle-text rules, listing the cards and conditions behind each count."

---

### Task 7: Combos from Commander Spellbook

**Files:** `src/cedh_brain/combos.py`, `tests/test_combos.py`.

**Interfaces:**
- `Combo` frozen dataclass: `id: str`, `cards: tuple[str, ...]` (names from `uses`, in order), `templates: tuple[str, ...]` (names of `requires` entries), `produces: tuple[str, ...]` (feature names), `steps: str` (the `description`), `prerequisites: str` (easy plus notable, joined by a line break, empty if none), `mana_needed: str | None`, `mana_value_needed: int | None`, `bracket_tag: str | None`, `popularity: int | None`, `status: str`, `identity: str`.
- `ComboReport` frozen dataclass: `included: tuple[Combo, ...]`, `almost_included: tuple[Combo, ...]` (only `almostIncluded`, the others are ignored in this plan), `retrieved_at: str`, `source: "Commander Spellbook"`.
- `parse_combos(payload: dict, retrieved_at: str) -> ComboReport`
- `find_combos(deck: Deck, cache_dir: Path, fetch=default_fetch, refresh=False) -> ComboReport` (one POST; the response is cached as one JSON file keyed by a SHA-256 of the sorted card list plus commanders; a hit does not call the fetcher; `refresh=True` re-requests; records `retrieved_at`)
- `compare_combos(first: ComboReport, second: ComboReport) -> ComboComparison` with `both`, `only_first`, `only_second` as tuples of combo ids with the combos in `ComboComparison.by_id`.

**Rules:**
1. Cards come only from `uses[*].card.name`; quantity defaults to 1 if absent. Keep the variants' order as returned.
2. `mana_needed` and `mana_value_needed` are `None` when the response holds null or an empty string; they are never defaulted.
3. A missing optional field is `None`/empty, never invented. A response with `results` missing raises `ValueError("unexpected Commander Spellbook response")`.
4. Request body lists each distinct card once with its summed quantity; commanders in order. One request per `find_combos` call, at most; the cache check comes first. Use the project `User-Agent`. Handle `HTTPError` the way `import_deck_url` does (`ImportFailed` wording). Honour a 429 once with `Retry-After`, as the TopDeck client does (reuse its delay helper if it can be shared without duplication; otherwise a small shared function in `fetch.py`).
5. Credit string constant `"Combos from Commander Spellbook"`.

**Tests (fail first), with `tests/fixtures/spellbook/find-my-combos-kinnan.json`:** `parse_combos` returns 15 included; the first has id `129-4131`, cards `("Kinnan, Bonder Prodigy", "Basalt Monolith")`, produces `("Infinite colorless mana",)`, `bracket_tag == "R"`, `popularity == 47424`, steps start with "Activate Basalt Monolith's first ability". A three-card combo (`129-1247-6006`) has cards `("Kinnan, Bonder Prodigy", "Pili-Pala", "Enduring Vitality")`. `almost_included` has 3 entries (trimmed fixture). `find_combos` with a recording fetcher makes one POST on the first call and none on the second (same cache dir), and one more with `refresh=True`; the POST body holds each card once. A payload without `results` raises `ValueError`. `compare_combos` of the report against a report with the first two combos removed gives `only_first` of those two ids.

**Commit message:** "Load combos from Commander Spellbook for a deck, cache the answer, and compare the combos of two decks. Proven with a saved real response."

---

### Task 8: Combo speed and play style (estimates with reasons)

**Files:** `src/cedh_brain/deckstats/profile.py`, `tests/test_deckstats_profile.py`.

**Interfaces:** `combo_speed(report: ComboReport, deck: ResolvedDeck) -> ComboSpeed`; `play_style(facts: ProfileFacts) -> PlayStyle`; `profile_facts(deck: ResolvedDeck, tags: TagSummary, combos: ComboReport, composition: Composition) -> ProfileFacts`.

`ComboSpeed`: `fastest: str | None` (combo id), `cheapest_value: int | None` (the smallest `sum of mana_value of the combo's cards that are in the deck` among included combos; the commander counted when a combo uses it), `two_card_count: int`, `included_count: int`, `basis="estimate"`, `reasons: tuple[str, ...]`, `confidence="low"`. Reasons state the assumption: "mana value of the pieces is a stand-in for how fast the combo comes together; tutors, ramp and prerequisites are not modelled".

`ProfileFacts`: `fast_mana: int` (nonland nonland-cards with mana value 0 to 2 that have `produced_mana`, counted by quantity), `ramp`, `draw`, `interaction` (counterspell plus removal), `free_interaction` (free spells that are also counterspell or removal), `two_card_combos`, `average_mana_value`, `land_count`.

`PlayStyle`: `label: str`, `reasons: tuple[str, ...]`, `basis="estimate"`, `confidence`.

**Labels and rule (first matching row wins; the rule is printed with the result):**

| Label | Rule |
|---|---|
| `fast combo` | `two_card_combos >= 3` and `fast_mana >= 6` and `average_mana_value <= 2.0` |
| `combo with backup` | `two_card_combos >= 1` and `interaction >= 8` |
| `control` | `interaction >= 12` and `two_card_combos == 0` |
| `midrange` | none of the above |

Every label lists the measured values that decided it as `reasons`, for example "3 two-card combos (rule: 3 or more)". Confidence is `"low"` when fewer than 20 nonland cards are known, otherwise `"medium"`. The thresholds are working numbers of this plan and are printed as such: "thresholds are this tool's rule of thumb, not an official definition".

**Tests (fail first):** hand-built `ProfileFacts` give each label, with the deciding reasons listed; a boundary case at each threshold (exactly 3 combos and 6 fast mana is `fast combo`; 2 combos is not). `combo_speed` on the parsed Kinnan fixture against a hand-built resolved deck: `two_card_count` equals the number of included combos with two cards (count them from the fixture in the test: they are `129-4131`, `4222-5168`, `129-4222--140`, `3525-5168`, `1562-4762`, `129-3525--140`, `1355-4222`, `1355-3525`, so 8), and `fastest` is the one with the smallest value (the test builds the mana values it needs).

**Commit message:** "Estimate combo speed and a play-style label from measurable deck facts, printing the rule and the reasons behind each result."

---

### Task 9: One report for a deck, and a script

**Files:** `src/cedh_brain/deckstats/report.py`, `scripts/deck_report.py`, `tests/test_deck_report.py`.

**Interfaces:** `deck_report(source: str, store: CardStore, combo_cache: Path, fetch=default_fetch, refresh_combos=False) -> DeckReport` (uses `load_deck`, `resolve_deck`, `legality_warnings`, `composition`, `mana_analysis`, `hand_odds`, `tag_summary`, `find_combos`, `combo_speed`, `play_style`); `DeckReport.sections()` returns an ordered list of `(title, basis, lines)` where each line is text with its number and sample or rule; `DeckReport.to_dict()` for the page and skill later.

**Script:** `uv run python scripts/deck_report.py SOURCE [--refresh-combos]` where SOURCE is a link, a file path or `-` for text on standard input. Prints sections with a header line `[exact]`, `[counted]` or `[estimate]`, then the credits: `Card data from Scryfall`, `Combos from Commander Spellbook`, and `Deck list from EDHTop16` when the importer was `edhtop16`. Uses `data_dir()/cards` for the card cache and `data_dir()/combos` for combos.

**Tests (fail first):** with fake fetchers and a hand-built 6-card deck as text, the report has the sections in order (Legality, Composition, Mana, Opening hands, Counted, Combos, Profile), every section header names its basis, the legality warnings list matches `legality_warnings`, the credits appear, and no network function is called except through the injected fetchers. A deck with a card Scryfall does not know lists it under `missing` and still reports the rest.

**Commit message:** "Assemble one labelled report for any deck from a link, file or pasted text, with a script to print it."

---

### Task 10: Gates, a check on the owner's Kinnan list, and the merge

**Files:** `docs/recon/2026-12-09-source-recon.md` (a "Plan 3 live checks" section), nothing under `src/` unless a gate or check finds a defect (then fix it with a test first).

- [ ] **Step 1: Gates.** Run crapper, dryer and mutator (`--no-coverage --mutate-all`) over `src/cedh_brain` and `scripts` for the plan 3 files: `importers/edhtop16.py`, `importers/load.py`, `cards/resolve.py`, `deckstats/composition.py`, `deckstats/mana.py`, `deckstats/hands.py`, `deckstats/tags.py`, `combos.py`, `deckstats/profile.py`. Expected: no function at complexity 10 or above, no duplicates, every mutant killed. Write each survivor's missing test.
- [ ] **Step 2: Live check of the importers** (three small requests, sparse, with the project User-Agent): load `https://edhtop16.com/tournament/mana-masters-winter-2026/decklist/1N4T28IVAAM7AP2SFVI1ceizYt73` through `deck_report.py` and check the commander, 99 main cards and zero warnings; load the owner's Archidekt deck `https://archidekt.com/decks/28932326/cedh_artifact_kinnan_deck` and one public Moxfield deck (use `Mi4yPy0jFUGPx6pI5x3OVw` from the recon) and check both load a full deck. The Archidekt deck must stay Unlisted.
- [ ] **Step 3: Check the Kinnan numbers.** Run `deck_report.py tests/fixtures/spellbook/kinnan-decklist.txt` (this fetches the roughly 100 cards from Scryfall once into `data/cards`, about 0.1 s apart). Compare with the owner's notes (`/Users/xem/Downloads/Kinnan_Session_Notes.md`, lines 165-166): "blue is 59% of your pips but 38% of your production; green is 41% of both", and "about 9 blue pips are on cards you normally cast for free (Force of Will, Force of Negation, Misdirection, Mindbreak Trap, Fierce Guardianship)". The list has changed since those notes, and counting rules differ between tools (hybrid, free spells, sources), so the comparison is: print our figure next to the noted figure, and explain every difference larger than 3 percentage points in the recon section. Do not tune a rule to hit a noted figure. Also check by hand against the decklist file: the land count, the number of cards with mana value 0, and the three biggest curve buckets.
- [ ] **Step 4: Record.** Write the results, the differences and the gate results into the recon section; commit docs only.
- [ ] **Step 5: Final whole-branch review**, fix findings, then merge `plan-3-deck-stats` into `master` locally, remove the worktree, and record any deltas in `docs/superpowers/plans/2026-12-09-cedh-brain-plan-3-deltas.md`.

---

## Expected end state

- `load_deck(source)` loads any of: Moxfield link, Archidekt link, EDHTop16 decklist link, pasted text.
- `deck_report` gives, for any deck, exact composition, curve, pips against sources, opening-hand odds and early color access; counted interaction, ramp, draw and free spells with the cards and conditions behind them; combos with steps; and labelled estimates for combo speed and play style.
- Everything is labelled exact, counted or estimate; credits are printed.
- New tests prove each rule; no test contacts a site.
- Test count: plan 2 ended at 145 (plus tests added after); report the real total after each task and do not bend a test to a figure.
