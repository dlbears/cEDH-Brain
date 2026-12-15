# cedh brain, plan 9: the redesigned responsive workspace page

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> For the implementing agent: test-first (ub-mode) for every behaviour change. The page shows only numbers the
> library computed; the redesign changes presentation and interaction, never a statistic, its label, or its sample size.

**Goal.** Rebuild the plan 7 page as a polished, responsive, accessible interface, using the saved cedh.io pages as
the visual reference for every screen they show, and our own choices on top wherever they make the page clearer,
faster to move around in, or nicer to use. Day and night themes with a toggle (system preference by default, choice
remembered), a consistent top bar and navigation, legible charts, sortable searchable tables, sensible loading and
empty states, keyboard operation throughout, and a compare-decks flow where either deck can come from a link, pasted
text or a saved deck.

**Reference (local files only, never cedh.io itself).** The owner's saved pages in `/Users/xem/Downloads/` (deck
analysis "Carlos Casiano | Brainstorm: Tacoma's cEDH Open 10k$", package pages ×3, threat analysis, "How deck
analysis works") with their asset folders, the earlier `docs/recon/reference/cedh-io-turbo-boy-analysis.htm`, and
the plain-text extracts in `docs/recon/reference/`. Moxfield and Archidekt conventions are the reference for the
parts cedh.io does not show (deck editing, card search, boards, versions). We mirror layout, hierarchy, spacing,
typography and component shapes with our own code; no cedh.io stylesheet, script or image file is copied into the
repository, and nothing is fetched from cedh.io at runtime or in tests.

**Standing limits.** Every number comes from the library through the local API with its label (exact / counted /
estimate) and sample size; unknown is `n/a (reason)`, never 0; wording "associated with", never causal; Deck Rating
is derived from our per-card ratings, never cedh.io's composite formula; a commander is a set of names (partner
pairs show "A / B"); legality warned never blocked; only saved decks are editable; the server keeps binding
127.0.0.1 only with its CSRF-style checks; a cedh.io region without a counterpart in our library is omitted (noted
in the mapping), never faked.

**Depends on.** Plan 7 (branch `plan-7-workspace`) merged to master. This plan starts from a worktree branched off
master before the merge; the merge of master brings plan 7 in, and the redesign begins from what plan 7 built.

## Design system (docs/design-system.md)

Tokens mirror cedh.io's palette: the night theme takes cedh.io's dark values (background `#0f0f11`, card
`#141416`, text `#d4d4d7`, orange primary `#e9884d`), the day theme derives from cedh.io's light semantic tokens
(background `#fafafb`, card `#fff`, text `#18181b`, orange primary `#dd7537`). Two additions the mirror needs for
WCAG AA: a `--primary-text` token for orange used as text in the day theme (cedh.io's `#dd7537` is 3.15:1 on
white, below 4.5:1; we use `#a85a10`, 5.08:1), and a `--border-strong` token for interactive edges (cedh.io's
borders are decorative and below 3:1; inputs and focusable edges use `#85858d` night / `#64646b` day, ≥ 3:1).
Chart series take cedh.io's chart hues (orange, cyan, green, neutral grey, violet — colour-blind-safe as a set),
verified ≥ 3:1 against the chart surface in both themes as saved. System font stack in place of cedh.io's Geist
(offline rule). All measured values are recorded in the design system doc. Three-block theming: light on `:root`,
dark under `@media (prefers-color-scheme: dark)` for `:root:not([data-theme])`, explicit `[data-theme]` override
from the toggle; `color-scheme` follows; choice stored in `localStorage` (`cedh-theme`).

## Screens, each with reference and changes

Shell: top bar (brand, screen nav, theme toggle) + breadcrumb-style deck context as cedh.io; the persistent nav marks
the current screen (`aria-current="page"`) and is horizontally scrollable on phones; keyboard shortcuts `1`–`7`
switch screens (when not typing), `?` lists them; hash routing gives every screen a URL and reload survival.
*Reference:* cedh.io's dark navbar and breadcrumb. *Changes:* nav is a persistent local screen switcher instead of
a marketing menu; shortcuts and URLs are ours; no account/pricing items.

1. **Load a deck** — link or pasted text, saved-deck list, clear failure messages, loading state.
   *Reference:* cedh.io's import flow (paste a URL or plaintext, plaintext asks for the commander). *Changes:* a
   full screen instead of a modal; unsaved decks open as read-only previews with "save as my deck"; failures say
   what to try.

2. **Deck analysis** — the owner's summary dashboard, then: Quick Insights (four groups), the card statistics table
   (tabs This Deck / Missing Staples / Other Cards, search, Table/Cards view, sort, "Min entries" control,
   pagination), Known Combos (In Your Deck / Not In Deck tabs, search, combo cards with play rate, WR Δ, Conv Δ and
   a How-it-works dialog with the step-by-step text, one- and two-cards-away groups), Deck Composition (Type
   Breakdown and Mana Curve, ours vs the commander average), Commander Trends (win rate, meta share over time, seat
   rates) and Top Performing Decklists — each region rendered only when the library provides it; regions without a
   counterpart in our reports are omitted and noted here. *Reference:* the saved deck analysis page, region by
   region in the same order and proportions. *Changes:* every figure carries its basis label and sample size as
   small text (cedh.io shows bare numbers); deltas are coloured only when the library's significance rule says so,
   and never by colour alone (a sign glyph accompanies the colour); card rows get an accessible card-detail dialog
   (Oracle text, rating line with interval and sample, usage) that cedh.io shows only for supporters; the window
   and size selectors sit under the dashboard exactly as cedh.io's "Showing data from [X] in [Y]".

3. **Edit** — search with suggestions, add/remove/swap/quantity, live legality warnings, save version with note,
   version list, revert, unsaved-changes banner surviving reload. *Reference:* Moxfield/Archidekt deck-builder
   conventions (card search with typeahead and set info, quantity steppers, board sections). *Changes:* edits are
   server-side library operations with `base_version`; legality warnings are advisory and stay visible; a saved
   version is explicit (a "Save version" action with a note), not autosave.

4. **Suggestions** — pending list per deck (card out, card in, reason, author, age, base version), apply/dismiss,
   stale reason, applied version link. *Reference:* cedh.io has no counterpart; designed in its card/badge
   language. *Changes:* ours entirely; applying creates a version through the suggestion store.

5. **Package analysis** — package header (card images, "N Card Package", "Statistics in [commander]", include /
   exclude / any chips, "Decks with X AND Y"), the four figures (Sample Size, Inclusion Rate, Win Rate, Conv.
   Score), the selectors, Combos With This Package, Package Trends (win rate and inclusion rate over time with the
   dashed commander-average line), Best Results and This Package in Other Commanders (cards + a table).
   *Reference:* the saved package pages. *Changes:* labels and samples beside every figure; chips are real
   toggles with accessible state; the deck-as-package flow (a deck's non-basic cards as the package) is ours.

6. **Threat analysis** — up to four commander chips with remove, the selectors, one tab per commander (mana icons +
   label, active underline), search, combo cards as cedh.io's. *Reference:* the saved threat page. *Changes:*
   tabs are proper `role="tablist"` keyboard widgets; figures keep labels and samples.

7. **Compare decks** — two decks side by side. *Reference:* no cedh.io counterpart; two-column card layout in the
   same visual language, Moxfield-style list alignment. *Changes:* both slots accept a link, pasted text or a
   saved deck (details below).

Summary dashboard (owner requirement, beside the commander's card image): commander image left (one per commander,
"A / B" for a pair), mana icons + commander name, deck name as the large title, then two rows of four figures —

- "Decklist stats": Deck Rating (derived from our per-card ratings: the share of rated cards Strong / Average /
  Sub-optimal, with the share and the rated count stated and the derivation said in the UI); Win Rate Δ and Conv. Δ
  (the deck's non-basic cards as a package, matching decks versus the rest, where enough decks match; otherwise
  `n/a (reason)`); Cards Analyzed (deck cards with field statistics, of the deck's card count).
- "Commander stats": Meta Share (of all decks in the window), Cmdr Win Rate (with the number of decks), Conv. Score
  (top-cut performance), Total Games (recorded matches).
- Below: "Showing data from [window] in [size]" selectors that change the dashboard and every other number.

Compare decks (owner requirement): both slots accept a link, pasted text or a saved deck; the first slot is not
limited to saved decks; an unsaved deck shows as a read-only preview marked "preview — not saved" with "save as my
deck" (copy-to-editable) and no edit controls. If the API rejects an unsaved preview deck for comparison or
analysis, add the smallest library-style extension that accepts it (tested offline, existing endpoints unchanged).

## Components

Charts: inline SVG in cedh.io's style (thin grid, small axis labels, orange/cyan series, dashed average lines) with
our requirements on top: title says what is shown, labelled axes and units, basis label and sample size visible,
intervals and middle-half bands legible, tooltips/tap details, `role="img"` + `aria-label`, and a text table under
every chart; no unknown value drawn as zero ("n/a (reason)" text instead).

Tables: real `<table>` semantics, sticky header, sortable header buttons with `aria-sort`, search above, container
scroll at phone width, ≥ 44 px touch rows.

Cards and badges: cedh.io's card style (`--card` surface, 0.75rem radius, 1px `--border`, subtle shadow), stat
figures with the value large and the label/sample line small underneath, mana icons and colour-identity pills.

States: loading skeletons/spinners with elapsed time for slow analyses (30+ s rating report — never a frozen page);
empty states with the next action; error banners that say what to try; toasts for saves; dialogs are native
`<dialog>` with focus trap and Escape.

## Accessibility and responsive acceptance

Real forms and buttons; accessible names on every control; landmarks and headings in order; visible `:focus-visible`
ring everywhere; full keyboard operation (nav, tabs, tables, dialogs, selectors); 4.5:1 text and 3:1 UI-edge
contrast in both themes including chart colours; no information by colour alone; `prefers-reduced-motion` honoured;
no horizontal overflow at 360 px and 768 px on every main screen; layouts adapt phone → tablet → wide desktop.

## Tests (test-first; existing Playwright tests kept passing or deliberately updated)

- Theme: toggle switches both themes (computed styles checked), persistence across reload, system default with no
  stored choice.
- Responsive: no horizontal overflow at 360 px and 768 px on each main screen; "after" screenshots taken at the
  same widths as the saved cedh.io pages (1440/768/360) for side-by-side comparison.
- Dashboard: every figure present with label and sample, n/a cases, a partner pair (both images, "A / B"), the
  selectors changing the numbers.
- Card image: an image that fails to load shows the placeholder and the Scryfall link (new tab).
- Compare: first slot from a link or pasted deck shows a read-only preview and "save as my deck"; saved-vs-saved
  and preview-vs-saved render; unsaved deck shows no edit controls.
- Keyboard: nav, tabs, dialog focus trap + Escape, sortable table.
- Existing plan 7 behaviours still pass, updated where the DOM changed deliberately; a missing browser fails with
  an install hint, never skips.

## Gates

Crapper worst CC under 10, dryer, and the mutation wrapper for each new or changed Python file under `src`
(`python scripts/mutate_progress.py --no-coverage --mutate-all <file>`); JavaScript verified by the browser tests
and a real-browser pass on the owner's data (every screen, both themes, 360/768/1440 px, before/after screenshots
under `docs/recon/plan9-*.png`, recorded in the source-recon doc). Whole suite green before each commit.
