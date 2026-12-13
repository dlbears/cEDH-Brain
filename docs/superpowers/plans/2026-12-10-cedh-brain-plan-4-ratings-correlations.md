# cEDH brain, plan 4: card ratings, insight groups and correlations

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> **For agentic workers:** use superpowers:subagent-driven-development. Follow ub-mode (`.omp/skills/ub-mode/SKILL.md`): the failing test comes first, then the smallest change. Steps use checkbox syntax.

**Goal:** for any commander with enough tournament decks, compare any deck's cards with that commander's tournament field: play rate, win-rate and top-cut differences (shrunk toward the commander's average, with a likely range), a rating per card, four insight groups, and associations within the commander's field (card pairs, combos, builds), all guarded against false findings. Spec section 7 ("Card ratings", "Correlations within one commander", "Safeguard against false findings"), build order step 7.

**Not in this plan:** the editing page and saved decks (plan 5); the omp skill and the agents (plan 6); comparison of two decks side by side (plan 5 uses this plan's output).

**How this plan is written:** like plan 3 it fixes behaviour, formulas, interfaces and expected numbers and leaves code and exact tests to the implementer under ub-mode. Every formula that decides a number is written here so a reviewer can check the code against it. Statistical code is checked with data whose true answer is known (planted effects, pure noise, a deliberately lucky result); that is how this plan meets the spec's rule that "a case where a lucky result must not pass" is tested.

## What the real data looks like (measured on the saved snapshot, 2026-12-10)

Kinnan, Bonder Prodigy over the last 180 days before the newest saved tournament:

| Fact | Value |
|---|---|
| Entries with a decklist | 3,460 (every entry that names this commander has one, by construction) |
| In tournaments with a known top cut | 3,062 |
| Games per deck | median 5, mean 4.5 (draws count as games) |
| Distinct card names | 1,110; in at least 10 decks 471; at least 30 decks 350; at least 100 decks 253 |
| Distinct 99-card lists | 2,818 of 3,460; the most repeated list appears 19 times |
| Distinct players | 1,547; one player has 31 entries |
| Tournaments with a Kinnan deck | 1,420; at most 35 Kinnan decks in one tournament |

Consequences the plan is built on:

1. **A deck has few games, so single-deck results are noise.** A card in 100 decks rests on about 450 games, so a win-rate difference has a standard error near 2 percentage points; real effects of a card are about one to five points. Shrinkage and intervals are required, not decoration.
2. **Decks are not independent.** One player enters many times, often with near-identical lists. Intervals use the player as the cluster (formula below).
3. **Card names are spelled two ways in the tournament data.** 356 names in a 30-day sample contain ` // ` and 154 of the front-face names also exist as a `Front // Back` name. Every card name is reduced to its front face (`snapshot.front_face`) before anything is counted, or play rates would be split between spellings. Basic lands (`Forest`, `Island`, `Swamp`, `Mountain`, `Plains`, `Wastes` and every `Snow-Covered` basic) are left out of ratings and correlations: their play rate is not a choice.
4. **Combos can be tested for the whole field from one request.** `POST /find-my-combos` with the commander and the 471 cards seen in at least 10 Kinnan decks returned 158 included combos in one 4.2 MB response (70 two-card, 80 three-card, 7 four-card, 1 five-card). A deck "runs" a combo when it holds every piece; no per-deck request is needed.

## Real data already saved (do not refetch)

| File | What it is |
|---|---|
| `tests/fixtures/field/kinnan-sample.jsonl.gz` | A `Snapshot` file (plan 2 record format, load with `Snapshot(path)`) with 289 real Kinnan entries in 283 tournaments, every 12th entry of the 180-day field ordered by tournament id and player id; 257 tournaments have a known top cut; 260 distinct players. Entries have full decklists. It is for plumbing and plausibility tests only; statistics are tested on constructed data. |
| `tests/fixtures/field/kinnan-pool-cards.txt` | The 471 card names (one per line) seen in at least 10 of the 3,460 Kinnan decks, the pool sent to Commander Spellbook. |
| `tests/fixtures/spellbook/find-my-combos-kinnan-pool.json` | The real `find-my-combos` response for that pool, trimmed to `identity` and the 158 `included` combos (other lists emptied). Parse it with `combos.parse_combos`. |
| `docs/recon/reference/cedh-io-turbo-boy-analysis.htm` | The owner's saved cedh.io page (git-ignored). Gives the reference examples used in Task 8. |

## Standing constraints (all tasks)

- Python 3.12+, standard library only. Tests never contact a site.
- Every number a function returns is labelled `basis`: `exact` (a count of saved records), `counted`, or `estimate` (a shrunk, modelled or tested quantity), with `n` (decks) and, for win rates, `games`. A field a source cannot supply is `None`, never zero. A figure below the minimum sample is returned as `None` with `reason = "not enough data"`, never hidden.
- Wording of every association is "associated with", never "causes".
- Works for any commander and any deck; nothing may name a commander or a card outside tests and the saved Turbo Boy reference numbers in Task 8.
- Unknown top cuts are not misses: conversion statistics use only entries from tournaments with `top_cut > 0 and cut_known` (the base plan 2 uses everywhere).
- Quality gates at the end: crapper (no function at 10 or above), dryer (no duplicates), mutator (`--no-coverage --mutate-all`, every mutant killed) on each new module. `.tools/` exists on `master` (language pack pinned to `tree-sitter-language-pack==1.5.0` in each venv).
- Credits wherever field numbers appear: `Data provided by TopDeck.gg`; combos `Combos from Commander Spellbook`.

## Definitions used by every task

- **Field** for a commander: the entries of `commander_entries(snapshot, commander)` that have a complete decklist (`is_complete`), within an optional window (`Snapshot.last_days(n)` first, default 180).
- **Deck cards:** the set of front-face names of the main-deck cards, basic lands removed, commander excluded.
- **Games, wins:** per entry `w = wins`, `g = wins + draws + losses` (draws count as games and not as wins, as in plan 2's `win_rate`). Entries with `wins`, `draws` or `losses` unknown add no games.
- **Cut:** an entry made the top cut when its `player_id` is in `tournament.cut_player_ids`; only entries from tournaments with `top_cut > 0 and cut_known` have a cut outcome (`c = 1` or `0`); others have none.
- **Cluster:** the entry's `player_id` (an entry with an empty id is its own cluster).
- **Ratio estimate with cluster variance.** For a group of entries `S` with a quantity `y_i` per entry and an exposure `x_i` per entry (for win rate `y = w`, `x = g`; for conversion `y = c`, `x = 1` over entries that have a cut outcome): `p = Σy / Σx`. Per cluster `j`, `u_j = Σ_{i in j} (y_i - p x_i)`. Variance `V(p) = Σ_j u_j² / (Σx)²` times the small-sample factor `m/(m-1)` where `m` is the number of clusters (undefined, so the estimate is `None`, when `m < 2`).
- **Difference between two groups** (decks with a card, decks without): `Δ = p_with - p_without`, `se = sqrt(V(p_with) + V(p_without))` (groups treated as independent; a player appearing in both groups makes this slightly conservative, and the report says so).

---

## File map

| Path | Responsibility |
|---|---|
| `src/cedh_brain/field/__init__.py`, `field/field.py` | `CommanderField`: the normalised entries of one commander. |
| `src/cedh_brain/field/estimates.py` | Ratio estimate with cluster variance, difference, Wilson and normal intervals. |
| `src/cedh_brain/field/shrinkage.py` | Empirical-Bayes shrinkage of many differences. |
| `src/cedh_brain/field/ratings.py` | Per-card statistics and ratings for a deck. |
| `src/cedh_brain/field/insights.py` | The four insight groups. |
| `src/cedh_brain/field/safeguards.py` | Benjamini-Hochberg, tournament hold-out split, the confirmation rule. |
| `src/cedh_brain/field/associations.py` | Card pairs, combos and builds, each guarded. |
| `src/cedh_brain/field/rating_report.py`, `scripts/deck_ratings.py` | One labelled report and a script. |

---

### Task 1: The commander field

**Files:** `field/field.py`, `tests/test_field.py`.

**Interfaces:**
- `FieldEntry` frozen dataclass: `tid: str`, `player_id: str`, `cards: frozenset[str]`, `wins: int | None`, `draws: int | None`, `losses: int | None`, `cut: bool | None` (None when the tournament's cut is unknown or none was declared), `started_at: int | None`, `tournament_size: int`.
- `CommanderField` frozen dataclass: `commanders: tuple[str, ...]`, `entries: tuple[FieldEntry, ...]`, `window_days: int | None`, `snapshot_span: tuple[int, int] | None`; method `__len__`.
- `build_field(snapshot: Snapshot, commander: str, *, since_days: int | None = 180) -> CommanderField`
- `normalise_cards(cards) -> frozenset[str]` (front face, basic lands removed, quantity ignored).
- `BASIC_LANDS: frozenset[str]` constant.

**Rules:**
1. `commander` is matched on its front face like `commander_entries` does. Partner pairs are out of scope for this plan: an entry whose commanders are two names is counted in the field of each name, as plan 2 does, and the field's `commanders` records the one name asked for. State this limit in the module docstring.
2. Only entries with a complete decklist (`is_complete`) enter the field. `tournament_size` is the number of standings of the tournament; `cut` per the definition above.
3. `normalise_cards` strips each name through `front_face`, drops every basic land (`Forest`, `Island`, `Swamp`, `Mountain`, `Plains`, `Wastes` and the same with a `Snow-Covered ` prefix), removes the commander's own name, and returns a frozenset (a card with quantity 2 is one name; singleton format makes this the same thing except for relentless-style cards, which is acceptable and stated).
4. `build_field` applies `since_days` through `Snapshot.last_days`, so the anchor is the newest saved tournament. An empty result is a field with no entries, not an error.

**Tests (fail first):** a hand-built snapshot with three tournaments: entries with an incomplete deck are excluded; an entry in a tournament with an unknown cut has `cut is None`; with a known cut and the player in `cut_player_ids` has `cut is True`, otherwise `False`; with `top_cut == 0` has `cut is None`; `normalise_cards` maps `Esika, God of the Tree // The Prismatic Bridge` and `Esika, God of the Tree` to the same name, drops `Forest`, `Snow-Covered Island` and `Wastes`, drops the commander; `since_days` keeps only the window; a different commander's entries are excluded. With the real sample fixture: 289 entries, every entry has the commander absent from `cards`, no `Forest` anywhere, and the set of distinct names has no pair differing only by ` // ` suffix (assert this: it pins the normalisation on real data).

**Commit message:** "Build a commander's tournament field with card names reduced to their front face and basic lands left out."

---

### Task 2: Estimates, intervals and shrinkage

**Files:** `field/estimates.py`, `field/shrinkage.py`, `tests/test_field_estimates.py`, `tests/test_field_shrinkage.py`.

**Interfaces:**
- `Ratio` frozen dataclass: `value: float | None`, `variance: float | None`, `numerator: float`, `denominator: float`, `clusters: int`.
- `ratio_estimate(items: Iterable[tuple[str, float, float]]) -> Ratio`, items are `(cluster, y, x)`.
- `Difference` frozen dataclass: `delta: float | None`, `se: float | None`, `with_: Ratio`, `without: Ratio`.
- `difference(with_items, without_items) -> Difference`
- `normal_interval(estimate: float, se: float, z: float = 1.96) -> tuple[float, float]`
- `Shrunk` frozen dataclass: `raw: float`, `se: float`, `shrunk: float`, `low: float`, `high: float`, `tau2: float`, `factor: float`.
- `shrink(differences: Sequence[tuple[float, float]]) -> list[Shrunk]` over `(delta, se)` pairs.

**Rules (the formulas are binding):**
1. `ratio_estimate`: `p = Σy/Σx`; per cluster `u_j = Σ(y - p x)`; `variance = (m/(m-1)) · Σu_j² / (Σx)²` with `m` clusters; `value` and `variance` are `None` when `Σx == 0` or `m < 2`.
2. `difference`: `delta = p_with - p_without`, `se = sqrt(V_with + V_without)`; `None` when either side is `None`.
3. `shrink` (empirical Bayes, normal-normal, DerSimonian-Laird): with `w_i = 1/se_i²`, `k` items, `Q = Σ w_i (δ_i - δ̄_w)²` where `δ̄_w = Σ w_i δ_i / Σ w_i`; `tau2 = max(0, (Q - (k - 1)) / (Σw - Σw²/Σw))`; for each item `factor_i = tau2 / (tau2 + se_i²)`, `shrunk_i = δ̄_w + factor_i (δ_i - δ̄_w)` (shrink toward the weighted mean, the commander's average effect), posterior variance `factor_i · se_i²`, interval `shrunk ± 1.96 · sqrt(factor_i · se_i²)`. With `k < 3` or `tau2 == 0` the factor is 0 and every shrunk value is `δ̄_w`; this is stated in the result as `reason`.
4. Pure functions of their input, deterministic, no randomness.

**Tests (fail first), values worked by hand in the tests:**
- `ratio_estimate` of one cluster is `None`-variance; two clusters `[("a",1,2),("b",0,2)]` give `p = 0.25` and `u_a = 1-0.5 = 0.5`, `u_b = 0-0.5 = -0.5`, `variance = (2/1)·(0.25+0.25)/16 = 0.0625`.
- Two decks of the same player are one cluster: the same data with the player ids merged gives a larger or equal variance than with distinct ids (assert strictly larger on a constructed case where the cluster's residuals share a sign).
- `difference` with groups of known `p` gives the expected delta and `se`.
- `shrink`: equal `se` and identical `δ` give `tau2 == 0` and `shrunk == δ̄`; items `[(0.05, 0.01)]*1 + ...` a case with large dispersion (for example deltas `0.10, -0.10, 0.12, -0.08` with `se` 0.01 each) gives `tau2 > 0`, `factor` near 1, `shrunk` near the raw values; a noisy item (`se` 0.20 with a raw 0.30) among precise ones near 0 is shrunk close to the mean. Compute the expected `tau2`, `factor` and `shrunk` by hand in the test for one small case of three items.
- `normal_interval(0.1, 0.02) == (0.1 - 0.0392, 0.1 + 0.0392)`.

**Commit message:** "Estimate rates with player-clustered variance, compare groups, and shrink many differences toward their weighted mean by a stated formula."

---

### Task 3: Card ratings

**Files:** `field/ratings.py`, `tests/test_field_ratings.py`.

**Interfaces:**
- `CardStat` frozen dataclass: `name`, `decks_with: int`, `decks_without: int`, `play_rate: float` (`decks_with / len(field)`), `games_with`, `games_without`, `win_rate_with: float | None`, `win_rate_without: float | None`, `win_delta: Shrunk | None` (in rate units, 0.01 is one point), `cut_with: float | None`, `cut_without: float | None`, `cut_delta: Shrunk | None` (conversion), `rating: str` (`"Strong"`, `"Average"`, `"Sub-optimal"`, `"Not enough data"`), `reasons: tuple[str, ...]`, `basis="estimate"`.
- `RatingRules` frozen dataclass with the working numbers: `min_decks_with = 30`, `min_decks_without = 30`, `strong_delta = 0.01`, `suboptimal_delta = -0.01`, `popular_play_rate = 0.25`.
- `card_stats(field: CommanderField, cards: Iterable[str] | None = None, rules=RatingRules()) -> dict[str, CardStat]` (all cards with at least one deck when `cards` is None).
- `rate_deck(field, deck_cards: Iterable[str], rules=RatingRules()) -> list[CardStat]` for a deck's own cards, in decreasing `win_delta.shrunk`.

**Rules:**
1. Per card, split the field into decks with and without it and apply `difference` to the win-rate items `(player, w, g)` (entries with unknown games are left out of both groups' win-rate items but still counted in `decks_with` and `decks_without`) and to the cut items `(player, c, 1)` over entries that have a cut outcome.
2. The shrinkage population is every card in `card_stats` that meets both minimum sample sizes, computed once per call, separately for win rate and for cut; a card below the minimum has `win_delta = None`, `rating = "Not enough data"` and the reason `"fewer than 30 decks with the card"` or `"... without the card"` (say which).
3. Rating rule, in order: `Not enough data` if below a minimum or `win_delta` is `None`; `Strong` if `win_delta.shrunk >= strong_delta` and `win_delta.low > 0`; `Sub-optimal` if `win_delta.shrunk <= suboptimal_delta` and `win_delta.high < 0`; otherwise `Average`. The reasons list the numbers that decided it, for example `"shrunk win-rate difference +1.3 points (likely range +0.2 to +2.4), 118 decks with the card"`.
4. The thresholds are working numbers; Task 8 calibrates them against the real distribution before they are fixed, and the result is recorded. Print them with the rating.
5. A card in the deck that no field deck runs gets `decks_with == 0`, `rating == "Not enough data"`.
6. Everything is deterministic; iteration order is the card name order.

**Tests (fail first), on constructed fields (build `CommanderField` by hand):**
- A field of 400 decks where card A is in half the decks and decks with A win 10 points more (planted), cards B and C are random noise (a fixed pseudo-random pattern built in the test with a seeded `random.Random`): A is `Strong` with a raw difference near +0.10; B and C are `Average`.
- Planted `Sub-optimal`: decks with D win 8 points less: `Sub-optimal`.
- A card in 12 decks is `Not enough data` with the stated reason and `win_delta is None`.
- Shrinkage works in the ratings: a card in 35 decks with a raw +12 point difference and a large `se` has `shrunk` much closer to the mean than its raw value, and is not `Strong` (an unlucky-small-sample case that must not pass).
- Cluster effect: duplicate one player's winning entries many times with the same `player_id`: the interval widens compared with the same entries under distinct ids.
- `rate_deck` returns only the deck's cards in decreasing shrunk difference; a card with `win_delta None` sorts last.
- On the real sample fixture (`kinnan-sample.jsonl.gz`, 289 decks): `card_stats` runs in under 5 seconds, `Sol Ring` has a play rate above 0.8, every `play_rate` is between 0 and 1, no stat for a basic land.

**Commit message:** "Rate each card by its shrunk win-rate and top-cut difference against the commander's field, with a likely range, the decks behind it, and a written rule."

---

### Task 4: Insight groups

**Files:** `field/insights.py`, `tests/test_field_insights.py`.

**Interfaces:**
- `Insights` frozen dataclass: `high_performers`, `hidden_gems`, `consider_cutting`, `popular_missing`, each a tuple of `Insight` (`name`, `play_rate`, `win_delta: Shrunk | None`, `decks_with`, `reason`), plus `totals: dict[str, int]` (how many qualified before `limit`), `unrated_in_deck: int`, `no_usable_difference: int`, `rules: dict[str, str]`, `note: str | None`, `basis="estimate"`.
- `insights(field, deck_cards, rules=InsightRules()) -> Insights`
- `InsightRules`: `popular_play_rate = 0.25`, `high_performer_delta = 0.005`, `gem_delta = 0.01`, `cut_delta = -0.005`, `missing_play_rate = 0.50`, `limit = 5`.

**Rules (the written definitions are cedh.io's own words on the saved page; the numbers are working values calibrated in Task 8):**
- **High Performers** ("popular cards with above-average win rates"): deck cards with `play_rate >= popular_play_rate`, a usable win-rate difference (see below) and `win_delta.shrunk >= high_performer_delta`; sorted by shrunk difference, best first, at most `limit`.
- **Hidden Gems** ("lower play rate but outperforming expectations"): deck cards with `play_rate < popular_play_rate`, `decks_with >= min_decks_with`, `win_delta.shrunk >= gem_delta` and `win_delta.low > 0`; sorted by shrunk difference.
- **Consider Cutting** ("low play rate and below-average win rates"): deck cards with `play_rate < popular_play_rate` and a usable win-rate difference with `shrunk <= cut_delta`; sorted worst first.
- **Popular Cards Missing** ("high play rate cards not in this deck"): field cards not in the deck (and not the commander, not basic) with `play_rate >= missing_play_rate`, sorted by play rate, best first; shown with the play rate and `win_delta` when known.
- **Usable win-rate difference:** `win_delta is not None and win_delta.factor > 0`. A card whose factor is 0 was shrunk entirely to the commander average (tau2 = 0 because no card differed, or fewer than 3 cards were comparable), so its number is the field's common average and carries no individual information: it is not listed in High Performers, Hidden Gems or Consider Cutting. Such a card keeps its rating from `rate_deck`: `Average` with factor 0 (its number is the commander average, which is real) is not `Not enough data`, so `rate_deck` keeps it among the rated cards while the insight groups leave it out.
- **Unusable deck cards are counted:** `unrated_in_deck` is the number of deck cards whose `rating == "Not enough data"` (no evidence at all), and `no_usable_difference` is the number with `win_delta is not None`, `win_delta.factor == 0` and a rating other than `Not enough data` (the common-average case). Neither is listed in a group.
- Every threshold comes from `InsightRules` (and `min_decks_with` from `RatingRules`); nothing in `insights.py` hard-codes a number.
- Each insight carries a reason string naming its numbers and sample.

**Tests (fail first):** a constructed field with planted cards: a popular card with a +3 point effect is a High Performer, a rare card with a +6 point effect over 40 decks is a Hidden Gem, a rare card with a -4 point effect is Consider Cutting, a card in 70% of decks missing from the deck is Popular Missing; a deck card with 10 field decks appears in none of the first three and is counted in `unrated_in_deck`; ordering and `limit`; a card in the deck and also very popular is never in Popular Missing; the commander and basics are never listed; an empty field gives four empty groups with a note, not an error.

**Commit message:** "Group a deck's cards into high performers, hidden gems and cards to consider cutting, and list the popular cards it lacks, by written rules."

---

### Task 5: Safeguards against false findings

**Files:** `field/safeguards.py`, `tests/test_field_safeguards.py`.

**Decision recorded here (spec section 14 left it open):** every family of association tests is guarded twice: Benjamini-Hochberg false-discovery control at `q = 0.10` over all tests of that family in the discovery half, and replication in a held-out half chosen by tournament. A finding is reported as confirmed only if it passes both. Counts of tests run, passed and confirmed are always reported.

**Interfaces:**
- `benjamini_hochberg(p_values: Sequence[float], q: float = 0.10) -> list[bool]` (same order as the input).
- `split_by_tournament(tids: Iterable[str]) -> tuple[frozenset[str], frozenset[str]]` (discovery, confirmation): a tournament goes to confirmation when the first byte of `hashlib.sha256(tid.encode()).digest()` is below 128, else discovery; stable, no randomness.
- `normal_p_value(estimate: float, se: float) -> float` (two-sided, from `math.erfc`) and `one_sided_p(estimate, se, direction)`.
- `Finding` frozen dataclass: `label`, `estimate`, `interval`, `p_discovery`, `p_confirmation`, `passed_discovery: bool`, `confirmed: bool`, `n_discovery`, `n_confirmation`.
- `FamilyResult` frozen dataclass: `family: str`, `tests_run: int`, `passed_discovery: int`, `confirmed: int`, `findings: tuple[Finding, ...]` (only confirmed ones), `wording: "associated with"`, `rules: str`.
- `guard(family: str, discovery: Sequence[Candidate], confirmation: Sequence[Candidate], q=0.10, confirm_p=0.05, min_decks=20) -> FamilyResult` where a `Candidate` is `(label, estimate, se, n_decks)` for the same label in each half.

**Rules:**
1. Benjamini-Hochberg: sort `p` ascending, find the largest `k` with `p_(k) <= q·k/m`, reject the first `k`; `m` is the number of tests actually run (those meeting `min_decks`; a test below the minimum is counted as not run and listed in `skipped`).
2. A label passes discovery if BH rejects it. It is confirmed if additionally the confirmation half's estimate has the same sign and its one-sided p-value in that direction is at most `confirm_p`, and it also meets `min_decks` in the confirmation half.
3. The family result lists only confirmed findings, but always states `tests_run`, `passed_discovery` and `confirmed`, so a reader sees how many were tried.
4. Pure and deterministic; the split is by tournament so both halves contain whole tournaments (decks from one tournament never straddle).

**Tests (fail first):**
- `benjamini_hochberg([0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216], 0.05)` equals the textbook result for that list (`[True, True, False, ...]`: with `m = 10`, thresholds `0.005, 0.01, 0.015, 0.02, ...`, the largest k with `p_(k) <= q k / m` is 2); work it by hand in the test. All-equal p-values and an empty list.
- `split_by_tournament` is stable across calls and input order, partitions the input, and puts roughly half of 1,000 synthetic ids in each half (between 40% and 60%).
- `normal_p_value(1.96, 1.0)` is about 0.05 (within 0.001), `0.0` estimate gives 1.0.
- `guard` on constructed data with 200 candidates: 190 pure-noise candidates (a fixed seeded `random.Random` draws their estimates from a normal with sd equal to `se` in both halves) and 10 real ones (a large effect in both halves): at least 9 of the 10 real ones are confirmed, and the number of confirmed noise candidates over the 190 is at most 1; repeat for 20 fixed seeds and assert the total confirmed noise across seeds is at most 3.
- **The lucky result must not pass:** a candidate whose discovery estimate is 6 standard errors away from 0 but whose confirmation estimate is 0.2 standard errors with the same sign (p about 0.42) is not confirmed; one whose confirmation estimate has the opposite sign is not confirmed; one that fails `min_decks` in confirmation is not confirmed and is listed as skipped or unconfirmed with the reason.

**Commit message:** "Guard every family of associations with false-discovery control and a held-out check by tournament, and report how many tests were tried."

---

### Task 6: Associations within one commander

**Files:** `field/associations.py`, `tests/test_field_associations.py`.

**Interfaces:**
- `PairAssociation`, `ComboAssociation`, `Build` frozen dataclasses (fields below).
- `card_pairs(field, *, min_play_rate=0.10, min_both=20) -> FamilyResult`
- `combo_associations(field, combos: ComboReport) -> FamilyResult`
- `builds(field, *, staple_rate=0.60, min_size=25, similarity=0.5) -> tuple[Build, ...]`

**Card pairs (cards that appear together more often than chance):**
1. Candidate cards: field cards with `play_rate >= min_play_rate` (basics excluded). For each unordered pair `(a, b)` with `both = decks with both >= min_both` compute the 2x2 table `(both, only_a, only_b, neither)`.
2. Statistic: log odds ratio `L = ln(((both+0.5)(neither+0.5)) / ((only_a+0.5)(only_b+0.5)))`, `se = sqrt(1/(both+.5)+1/(only_a+.5)+1/(only_b+.5)+1/(neither+.5))`, lift `= both·N / ((both+only_a)(both+only_b))`. Estimate and `se` are on the log-odds scale; the likely range is `exp(L ± 1.96 se)`.
3. The discovery and confirmation halves come from `split_by_tournament`; candidates are built from each half separately and passed to `guard`. Only pairs with a positive lift are reported as "appear together more often than chance"; strongly negative pairs are reported as "appear together less often" in the same finding list with the sign shown.
4. Performance: 350 candidate cards means about 61,000 pairs; use bit-vectors (each card's decks as a Python integer, `(a & b).bit_count()`) so the whole family runs in seconds on 3,000 decks. A test on the real sample asserts it finishes within 20 seconds.

**Combos and how the decks running them placed:**
1. `combos.included` come from one `find_combos` call for the pool (Task 7's request). A deck "runs" a combo when its `cards` contain every piece after front-face normalisation (the commander counts as present when the combo lists it).
2. For each combo with at least `min_both` decks running it and at least `min_both` not: `difference` of win rate (decks running vs not running) and of top-cut rate with the cluster variance, per half, through `guard` as two families (`"combo win rate"`, `"combo top cut"`). The result states, per combo, the number of decks running it, the share of the field, and the two differences with likely ranges.
3. Also report, without a test, each combo's pieces so a reader sees which cards it is.

**Builds (groups of decks that share card sets):**
1. A card is a staple when its play rate is at least `staple_rate`; each deck is represented by its non-staple cards (as a bit-vector).
2. Deterministic leader clustering: process decks in order of `(tid, player_id)`; a deck joins the first existing build whose leader has Jaccard similarity `>= similarity` with it (`|A∩B| / |A∪B|`, defined as 0 when both are empty), otherwise it starts a new build. After the pass, builds with fewer than `min_size` decks are merged into an `"other"` group, listed last.
3. Each `Build` has: `index`, `decks`, `share_of_field`, `defining_cards` (non-staple cards whose play rate inside the build is at least 0.5 higher than in the field; the 8 strongest by that difference), `win_rate` and `conversion_rate` as `Ratio` with likely ranges, `games`, `entries_with_cut_outcome`, `basis="estimate"` and a note that builds are groups found by card overlap, not named archetypes.
4. Builds are descriptions, not tests; they are not passed through `guard`; each build's record carries its sample sizes and likely range, and the report says differences between builds that overlap in their likely ranges are not findings.

**Tests (fail first), on constructed fields:**
- Card pairs: planted: cards X and Y appear together in 60% of decks while each alone is in 50% (strong positive lift); pure noise cards elsewhere: X-Y is confirmed, at most one noise pair is confirmed, `tests_run` is the number of candidate pairs with `min_both`. A pair appearing together only because of one tournament cluster (all decks from one player) does not clear confirmation (the confirmation half lacks it).
- Combos: a field where decks that run combo Z win 12 points more (planted) and combo W is noise: Z confirmed, W not; the decks-running count equals the hand count; a combo with a piece not in any deck runs in none and is skipped with a reason; normalisation: a piece named `Esika, God of the Tree` matches a deck card `Esika, God of the Tree // The Prismatic Bridge`.
- Builds: constructed field with two clearly different non-staple card sets (A and B) plus 5% noise decks: two builds plus `other`, each `defining_cards` equals the planted set, deterministic across runs and input order shuffles (the sort makes it so); identical decks form one build; Jaccard of two empty non-staple sets is 0 and they do not merge.
- Real sample plumbing: `combo_associations` with `parse_combos(find-my-combos-kinnan-pool.json)` over the 289-deck sample runs and reports `tests_run` equal to the number of combos meeting `min_both`; the three functions together finish within 60 seconds.

**Commit message:** "Find card pairs, combos and builds within one commander's field, each guarded against false findings, with sample sizes and likely ranges."

---

### Task 7: Pool combos request, one report and a script

**Files:** `field/pool.py`, `field/rating_report.py`, `scripts/deck_ratings.py`, `tests/test_field_pool.py`, `tests/test_rating_report.py`, `tests/test_deck_ratings_script.py`.

**Interfaces:**
- `pool_cards(field, min_decks=10) -> tuple[str, ...]` (sorted names of cards in at least `min_decks` field decks, basics excluded).
- `field_combos(field, cache_dir, fetch=default_fetch, refresh=False) -> ComboReport`: builds a `Deck` of the commander plus the pool cards (each quantity 1, board `main`) and calls plan 3's `find_combos` (so the cache, one request, 429 handling and credit are the existing ones). The cache key already depends on the card list; a pool changes when the field changes, so a new window or a refreshed snapshot makes a new request, never a stale one.
- `rating_report(source, snapshot, store, combo_cache, fetch, since_days=180, refresh_combos=False) -> RatingReport` with `sections()` (list of `(title, basis, lines)`) and `to_dict()`; titles in order: `Field`, `Card ratings`, `Insights`, `Associations`.
- Script: `uv run python scripts/deck_ratings.py SOURCE [--since-days N] [--refresh-combos]`; SOURCE as in `deck_report.py` (link, file, or `-`); the deck's commander decides the field; prints the sections, then `Data provided by TopDeck.gg`, `Combos from Commander Spellbook` (only when a combo request or a cached combo report was used) and `Card data from Scryfall`.

**Rules:**
1. `Field` section: commander, window (ISO dates of the snapshot span used), decks in the field, decks with a known cut, players, games, and a warning when the field has fewer than 100 decks ("rating and association figures are weak below 100 decks") or fewer than 30 (`no ratings: field too small`, and the later sections print `not enough data` with the number of decks).
2. `Card ratings` section: each deck card with play rate, decks with/without, win-rate with and without, shrunk difference and likely range, top-cut difference, rating and reason; sorted by shrunk difference; the rule text printed once (`RatingRules`); cards with `Not enough data` listed after the rated ones with their field deck counts.
3. `Insights` section: the four groups with their numbers and rule texts.
4. `Associations` section: for the commander's field, the confirmed card pairs (top 10 by lift among those that include at least one card of this deck, plus the count of the rest), confirmed combos (with whether this deck runs each), and the builds with this deck's best-matching build marked (the leader with the highest Jaccard to this deck's non-staple cards, with the similarity shown); each family states `tests run / passed discovery / confirmed` and the wording "associated with, not caused by". A failed combo request prints `Combos unavailable: <message>` and the rest still prints.
5. Errors are shown, never hidden, and an internal bug is not turned into a message (catch `ImportFailed`, `UnexpectedComboResponse`, `CardDataError` as plan 3 does; nothing broader).
6. Every number carries its basis and sample. `to_dict()` is JSON-serialisable and holds every number a page needs (the per-card stats, the groups, the families with counts, the builds).
7. A missing snapshot file prints `no snapshot at <path>; run scripts/topdeck_fetch.py first` and exits 1; an empty or unrecognised deck exits 1 with a message; a commander not found in the snapshot prints `no field data for <commander> in the last N days (0 decks)`, exit 0 for the report with that explanation (a normal outcome for an unpopular commander).

**Tests (fail first):** `pool_cards` on the real sample: every card in at least 10 of 289 decks, sorted, no basics; `field_combos` with an injected fetcher serving the saved real pool response makes one POST (assert the body's commander and that the card count equals `len(pool_cards)+0` main entries) and the second call makes none; the report from a hand-built field and snapshot has the four sections in order with bases, shows the rule texts, shows the credits, and for a field of 20 decks says `no ratings: field too small`; the script `main` returns 1 for a missing snapshot and an unreadable deck, 0 for a normal run (injected fetchers; the snapshot is the real sample fixture); `to_dict` round-trips through `json.dumps`; no test calls a real network function.

**Commit message:** "Print one labelled report of a deck's card ratings, insights and the associations in its commander's field, with a script."

---

### Task 8: Calibration, gates, live checks and merge

**Files:** `docs/recon/2026-12-09-source-recon.md` (a "Plan 4 live checks" section), `docs/superpowers/plans/2026-12-10-cedh-brain-plan-4-deltas.md`; code only if a check finds a defect (fix with a test first).

- [ ] **Step 1: Gates.** crapper, dryer and mutator over every new module (`field/*.py`, `scripts/deck_ratings.py`); fix survivors with tests.
- [ ] **Step 2: Calibrate the working numbers on the real field.** On the full 180-day Kinnan field (data in `data/topdeck`), print: the distribution of `win_delta.shrunk` over cards with at least 30 decks (deciles), `tau2`, the number of cards per rating, and the number of cards in each insight group for the owner's Archidekt deck. Decide whether `strong_delta`, `suboptimal_delta` and the insight thresholds produce sensible group sizes (aim: roughly 5 to 15% of rated cards `Strong` and 5 to 15% `Sub-optimal`, so that `Average` is the large middle and the two ends are the exceptions). Change a threshold only if the distribution shows a clear reason; record before and after and the reason in the recon section. Never tune to match a saved page.
- [ ] **Step 3: Compare with the saved cedh.io page (Turbo Boy).** The saved page lists, for the owner's deck: Hidden Gems `Sanctum Weaver +4.92%`, `Disciple of Freyalise // Garden of Freyalise +4.88%`, `Prime Speaker Vannifar +3.60%`, `Knacksaw Clique +2.90%`; High Performer `Gene Pollinator +1.28%`; Consider Cutting `Muddle the Mixture` (4% play), `Urza's Saga` (6% play), `Pia, Aether Ascetic` (12% play), `Walking Ballista` (22% play), `Shifting Woodland`; Popular Cards Missing `Verdant Catacombs` 73% play, `High Fae Trickster` 66%, `Commandeer` 57%, `Mirrormade` 52%, `Flash Photography`. Print our values for the same cards over the same commander field (last 180 days) and set them beside these. The play rates are exact counts and should agree within a few points; the shrunk differences use a different (unpublished) shrinkage, so compare sign and rough size only. Record which agree and which do not and why; do not claim reproduction of a number whose formula is not known.
- [ ] **Step 4: Live checks** (no new site requests beyond one `find-my-combos` for the pool, cached): run `scripts/deck_ratings.py` on the owner's Archidekt deck (`https://archidekt.com/decks/28932326/cedh_artifact_kinnan_deck`, must stay Unlisted) and on the Moxfield deck `Mi4yPy0jFUGPx6pI5x3OVw`; check the field size matches `topdeck_compare.py --since-days 180` (3,460 decks), the report runs in under two minutes, and the associations section states its test counts. Pay attention to run time on the full field and report it.
- [ ] **Step 5: Final whole-branch review**, fix findings, merge `plan-4-ratings` into `master` locally, remove the worktree, record deltas.

---

## Expected end state

- `build_field` gives any commander's tournament field with consistent card names.
- `rate_deck` and `insights` give, for any deck, per-card ratings and the four insight groups with sample sizes and likely ranges.
- `card_pairs`, `combo_associations` and `builds` describe one commander's field, with every finding guarded by false-discovery control and a held-out check, and the counts of tests tried shown.
- `scripts/deck_ratings.py` prints one labelled report; `to_dict()` is ready for the page and the skill.
- Thresholds were calibrated on real data and recorded; no number is presented as identical to cedh.io's.
- Test count: plan 3 ended at 563; report the real total after each task and never bend a test to a figure.
