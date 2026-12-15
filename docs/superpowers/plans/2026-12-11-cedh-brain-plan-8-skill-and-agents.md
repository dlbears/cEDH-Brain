# cedh brain, plan 8: the omp skill, the judge and builder agents, the mock primer and chat visuals

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> For the implementing agent: test-first (ub-mode). Behaviour is specified; interfaces are the implementer's to design.
> Stdlib only. Spec sections 3, 8, 10, 11. Every number in a chat answer comes from a script's output, never from memory.

**Goal.** An omp project skill (`.omp/skills/cedh-brain`) that answers cEDH deck questions by running the project's
scripts and citing the saved data each answer used; a judge agent for rules questions; a builder agent for deck
opinions that writes proposed swaps into the pending-suggestion store and writes the narrative part of a mock primer;
a primer script that assembles the calculated sections of a deck's primer and marks narrative sections stale when the
deck changed; chat visuals taken from the same chart data as the page.

**Depends on.** Plan 7 (saved decks, suggestion store `src/cedh_brain/store/suggestions.py`, local API) for the
suggestion script and the saved-deck route of the primer; plan 6b (`cedh_brain.charts`, `to_svg`) for the chat
visuals. Both are built in parallel; each dependent task states what happens if it has not landed yet, and is finished
after the merge of that plan. Nothing here modifies a statistic computed by plans 1 to 6.

**House rules.** Tests never touch the network (Scryfall fixtures are saved copies of real responses under
`tests/fixtures`); unknown is `None` or `n/a (reason)`, never 0; every number labelled exact / counted / estimate with
sample size; "associated with", never causal; legality warned, never blocked; the agents never change a deck.
Gates on every new or changed `src` file: crapper (worst CC < 10), dryer (threshold 0.8), mutator `--no-coverage
--mutate-all` (all killed).

## What exists

`scripts/deck_report.py`, `deck_ratings.py`, `package_analysis.py` (`--json`), `threat_analysis.py` (`--json`),
`deck_compare.py` (`--json`), `topdeck_compare.py`, `serve.py`, `topdeck_fetch.py`. Report objects have `sections()`
(title, basis, lines) and `to_dict()`. `CardStore` (`cards/store.py`) caches Scryfall card records per name with
`retrieved_at`, paced and rate-limit aware. The card record carries `rulings_uri`. A saved copy of the Comprehensive
Rules (effective 6 November 2026) and of the owner's Kinnan card database (Oracle text and Scryfall rulings) is in
`/Users/xem/Downloads/kinnan_work/` (`kinnan_comprules.txt`, `kinnan_card_db.md`).

Agent files: omp loads project agents from `.omp/agents/<name>.md` (frontmatter `name`, `description`, `tools`);
project skills from `.omp/skills/<name>/SKILL.md`.

---

## Task 1: the saved Comprehensive Rules

Behaviour:
- A small reader for a saved copy of the Comprehensive Rules text: its effective date (the line "These rules are effective
  as of ...", `None` when absent) and a lookup of a rule number (`704.5k`, or `704.5` for all its subrules). Unknown
  number or a malformed number is a clear refusal, not an empty answer.
- The default copy is `data/rules/comprehensive-rules.txt`; a missing copy is reported with the path and how to save one.
Acceptance: tests on a real excerpt saved as a fixture (copied lines, with the effective-date line): date parsed; exact
rule; subrules of a parent; unknown rule `n/a`; malformed number refused; missing file message.

## Task 2: saved card rulings

Behaviour:
- `CardStore.rulings(name)` returns the Scryfall rulings of a card (source, published date when Scryfall gives one,
  comment), fetched from the card record's `rulings_uri`, saved under the card cache folder with `retrieved_at`, paced and
  rate-limit aware exactly like card records; a card with no rulings link or a failed request raises the existing
  `CardDataError` with the reason. A `refresh` path replaces the saved record.
- The fixture is a saved copy of the rulings the owner's Kinnan card database records (real rulings text); the fixture
  states that Scryfall dates are not in that copy, so dates are None and printed as "date not saved".
Acceptance: fake fetch returns the fixture; second call served from disk with no request; refresh replaces; 429 handled by
the existing path; a damaged saved rulings file is ignored and refetched.

## Task 3: card rules report and script

Behaviour: `scripts/card_rules.py CARD... [--rule NUMBER]... [--rules PATH] [--refresh] [--json]`
- For each card: name, mana cost, type line, Oracle text (`exact`, with the card record's `retrieved_at`), legality in
  Commander, the Scryfall rulings with their dates (or "date not saved") and the rulings' retrieval date; an unknown name
  is printed as not found, never silently dropped.
- For each `--rule`: the rule text from the saved copy with the copy's effective date; a missing copy is `n/a (reason)`.
- Two or more cards: each card's block, then the rules; `--json` prints the same data.
- Credits: Scryfall for card data and rulings; the rules copy's effective date is printed as its source date.
- The judge's answers quote the Oracle text, a ruling or a rule with the date of the saved data; the script prints those
  dates so the answer can.
Acceptance: unit tests with the saved fixtures (Kinnan's Oracle text and rulings, one card with no rulings, one unknown
name), `--json` shape, rule lookup, missing copy path; script `--help` test.

## Task 4: machine-readable deck reports

Behaviour: `scripts/deck_report.py` and `scripts/deck_ratings.py` gain `--json` printing the report's `to_dict()` (the
chat route reads exact numbers from it, the page reads the same objects).
Acceptance: JSON parses; keys of the text report's sections appear in the JSON; default text output unchanged (existing
tests pass unchanged).

## Task 5: the mock primer

Behaviour (`src/cedh_brain/primer/` library; `scripts/primer.py`):
- `primer.py SOURCE [--since-days N | --all-time] [--min-players N] [--narrative PATH] [--refresh-combos]` prints one
  markdown primer: a header (deck name or source, commanders, deck fingerprint, "saved as version N" or "not saved",
  generation date, the tournament window and filters from the rating report, credits); the calculated sections from
  the deck report and the rating report (regenerated on every run); then the narrative sections read from the narrative
  file.
- The narrative file is JSON: per section a title, text, written date, and what it was written for (deck fingerprint and,
  when saved, the version number). A narrative section whose fingerprint differs from the current deck is printed under
  its title with "STALE: written for version N; the deck has changed since (fingerprint ...)"; it is never rewritten
  automatically and an edit to the deck never triggers any agent.
- `primer.py SOURCE --narrative PATH --set-section TITLE --text-file PATH|-` writes one narrative section stamped with the
  current fingerprint (and version when known). This is the only write the builder agent makes.
- The fingerprint is a hash of the deck's commanders and card names with quantities and boards; the same deck from two
  sources has the same fingerprint.
Acceptance: fingerprint equality and change tests on hand-built decks; stale marking when the card list changes; a
regenerated calculated section differs when the deck changes and the narrative text is untouched; set-section stamps
and reads back; the primer for the saved Kinnan decklist fixture contains the calculated headings from both reports.

## Task 6: suggestions from the builder

Behaviour: `scripts/suggest.py add DECK_ID --out CARD --in CARD --reason TEXT --author builder`, `list DECK_ID
[--status pending]`, `show SUGGESTION_ID`, through the suggestion store of plan 7. Creating a suggestion changes nothing
about the deck. The builder agent only ever runs `add`.
- If plan 7 has not merged when this task starts, the task is finished after the merge: the script is written against the
  store's API as committed on plan 7's branch, with its tests, and merged master is re-tested.
Acceptance: add then list shows the suggestion as pending with its reason and author labelled as an opinion; show prints
base version; `--out` and `--in` both empty is refused; an unknown deck id is 404-equivalent exit with a message; the deck
is unchanged after add (version count and cards compared).

## Task 7: chart visuals in the chat

Behaviour: `scripts/chart.py KIND ...` (or documented snippets) draws a chart for the chat from the same chart data the
page uses (plan 6b's `cedh_brain.charts`), as inline SVG or a Mermaid block, with the text table beneath. Kinds: bars for
a card rating list, a forest of differences with intervals, the composition against the field, the mana curve with the
field's middle half. One form per idea; numbers come only from the library.
- If plan 6b has not merged, the chat route uses the text tables from the scripts and the task is finished after the merge.
Acceptance: each kind renders; the SVG has one bar or marker per row; "n/a" rows stay visible as text; the table twin equals
the rows; a test compares chart numbers with the report numbers for the Kinnan fixture.

## Task 8: the skill

`.omp/skills/cedh-brain/SKILL.md` (frontmatter `name: cedh-brain`, a precise `description` that triggers on cEDH and
Commander deck questions: analysing, comparing, rating, packages, pod threats, combos, "is this card worth playing in X",
building or tuning a deck, rules questions) and `references/`:
- `routing.md`: a table question -> script, with exact commands and flags, covering every script in `scripts/`.
- `labels.md`: how to read exact / counted / estimate, sample sizes, "associated with", `n/a (reason)`, the small-sample
  warning, legality warnings.
- `data.md`: what the snapshot is (span, filters, source), how to cite a number (window, filters, date, deck fingerprint or
  version), when data must be refreshed, how `topdeck_fetch.py` is rate limited, asking the owner before any fetch, the
  discreet external use rules (only the cached, documented paths; no other site).
- `examples.md`: a worked example for a solo commander and one for a partner pair.
- `agents.md`: routing to the judge and the builder, the boundary (rules vs opinion labels), the pending-suggestion flow.
- `visuals.md`: presenting results in chat (tables, the chart script or snippets once plan 6b has landed).
Acceptance: lint test (frontmatter has `name` equal to the folder and a non-empty `description`; every `scripts/...` path
named exists; every flag named in a code span exists in that script's `--help`; the routing table names every script).

## Task 9: the agents

- `.omp/agents/judge.md`: rules and card-interaction answers only. Tools: read, bash, grep, find. Reads the card rules
  script and the saved copy of the Comprehensive Rules; quotes Oracle text, a ruling or a rule number with the date of the
  saved data; says when it cannot verify a claim; never guesses a rule; labels its answer "Rules answer". Never writes.
- `.omp/agents/builder.md`: deck opinions. Tools: read, bash, grep, find (no edit or write tool). Reads the deck report,
  rating report, primer and the suggestion list; proposes swaps through `scripts/suggest.py add` with a reason; writes the
  narrative section of a primer only through `scripts/primer.py --set-section`; labels every output "Opinion"; never
  changes a deck; never overrides a legality warning or a combo result.
- Each file states which files the agent needs for the question and which it must not read.
Acceptance: the lint test in Task 8 covers both files; a test checks that the builder's file names no edit or write tool
and that the judge's file names no write tool.

## Task 10: live checks and the merge

- Run the same question through the chat route (script `--json`) and, once plan 7 has landed, the page's API for one
  saved deck; the numbers must match. Record the requests and numbers under "Plan 8 live checks" in
  `docs/recon/2026-12-09-source-recon.md`.
- Install check: omp discovers project skills under `.omp/skills` and project agents under `.omp/agents`; the owner is told
  what to do if a restart is needed.
- Final: full suite green on the branch after merging master; gates; `git merge --no-ff plan-8-skill` into master.
