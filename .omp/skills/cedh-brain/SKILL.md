---
name: cedh-brain
description: >
  Answers competitive Commander (cEDH) questions for the owner's local cedh brain project, the checkout that holds
  this skill. Use for any question about a Commander deck or commander: loading and analysing
  a deck from a Moxfield, Archidekt or EDHTop16 link or pasted text; deck statistics, mana, hands and combos; card
  ratings, insights and tournament performance against the field; comparing two decks of one commander; package
  questions ("is this card worth playing in X", what decks with a card do); pod threat analysis; building and tuning
  a deck; and Magic rules or card-interaction rulings. Every answer cites the saved tournament and card data it used,
  and every number comes from the project's scripts, never from memory.
---

# cEDH brain

A local tool for one owner's competitive Commander decks. Its scripts read a saved TopDeck.gg tournament snapshot,
saved Scryfall card data and Commander Spellbook combo data, and print labelled numbers. This skill runs those
scripts and answers from their output.

Project folder: the root of the checkout that holds this `.omp/` folder. From anywhere inside the checkout,
`git rev-parse --show-toplevel` prints it. Run every script from there with `.venv/bin/python scripts/<name>.py`
(or `uv run python scripts/<name>.py`). Runtime data lives in `data/` (not committed), or in the folder the
`CEDH_BRAIN_DATA` environment variable names.

## Ground rules

1. **Numbers come from scripts.** Run the script, read its output (`--json` where offered), and quote it. Never
   estimate a rate, count or rating from memory or from a previous answer. If a script cannot answer, say so.
2. **Cite the data.** Every answer ends with a data line: the snapshot span and tournament count, the field window and
   filters, the card and combo retrieval dates, and the deck's fingerprint or saved version. See `references/data.md`.
3. **Label every number** exact, counted or estimate, with its sample size. Show `n/a (reason)` as written; never turn
   an unknown into 0. See `references/labels.md`.
4. **"Associated with", never "causes".** Ratings and correlations are observations about tournament decks.
5. **Legality is warned, never blocked.** Report warnings from the deck report; do not refuse to analyse an illegal deck.
6. **A commander is a set of names.** One commander, or a partner pair ("A / B"), or a background pair. Pass it as the
   script's `--commander`; never assume a single name.
7. **Discretion.** Do not fetch tournament data, change the card cache or call any site beyond the scripts' cached,
   documented paths. Ask the owner before running `scripts/topdeck_fetch.py` (rate-limited, needs the owner's key).
   Never print the TopDeck key.
8. **Opinions are labelled.** Deck-building advice is an opinion, written as such. Rules answers are labelled as rules
   answers. Neither overrides a legality warning or a combo result computed from source data.

## Route the question

Use the routing table in `references/routing.md`; it names the exact command and flags for each question. In short:

| Question | Start with |
|---|---|
| What does this deck do, what are its numbers? | `scripts/deck_report.py` |
| How do its cards rate against the field? | `scripts/deck_ratings.py` |
| Is a card or a package worth it in this commander? | `scripts/package_analysis.py` |
| What will the other pod players bring? | `scripts/threat_analysis.py` |
| How do two decks differ? | `scripts/deck_compare.py` |
| What does the rules text or a ruling say? | `scripts/card_rules.py`, then the judge agent |
| Should the deck change? | the builder agent (`references/agents.md`) |
| A picture of the numbers | `scripts/chart.py` (`references/visuals.md`) |

Deck questions that need opinion or rules interpretation go to an agent (`references/agents.md`); the agent gets only
the script output it needs.

## Answer shape

- Lead with the answer, then the numbers that support it, each with its label and sample size.
- Show tables for comparisons (`references/visuals.md`); keep one form per idea.
- End with the data line (`references/data.md`).

## References

- `references/routing.md`: question to script, exact commands and flags.
- `references/labels.md`: exact, counted, estimate; sample sizes; "associated with"; `n/a (reason)`; small samples.
- `references/data.md`: the snapshot, windows and filters, how to cite, refresh, discretion.
- `references/examples.md`: worked examples for a solo commander and a partner pair.
- `references/agents.md`: the judge and builder agents, their boundaries, pending suggestions.
- `references/visuals.md`: presenting results in chat.
