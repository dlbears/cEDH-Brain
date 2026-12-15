# cEDH brain, plan 2: tournament data and field statistics Implementation Plan

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Save one year of competitive Commander tournament records from TopDeck.gg in a compact local snapshot, and calculate entries, play rate, win rate and conversion for each commander and card.

**Architecture:** Three additions to the existing library. `sources/topdeck.py` gains a windowed query; `snapshot.py` turns raw records into a small normalized form saved as gzip JSON lines and merged by tournament id; `fieldstats.py` computes the field statistics with stated formulas. Two scripts drive the live download and the comparison with a saved page. Tests use saved copies of real responses.

**Tech Stack:** Python 3.12 or newer, standard library only, `pytest`, `uv`. Quality gates from ub-mode: crapper, dryer, mutator.

**Spec:** `docs/superpowers/specs/2026-12-09-cedh-brain-design.md` (build-order steps 3 and 6). Changes made during plan 1: `docs/superpowers/plans/2026-12-09-cedh-brain-plan-1-deltas.md`.

Manual commands from plan 2 onward start in the project folder (the checkout root) on the main branch, which was `master` when this plan was written and is `main` now.

## Measured facts this plan is built on (2026-12-09, live, format `EDH`)

| Fact | Value |
|---|---|
| 7 days: tournaments, entries, entries with a structured deck | 313, 5295, 2158 |
| Kinnan entries in that week | 169 |
| Entries without a structured deck | They have no decklist text and no commander in the rounds data (737 of 737 in a 3-day sample). They are entries where no deck was submitted, so commander and card statistics cover entries with a submitted deck only. Task 5 prints that coverage and the gap between covered and all entries.
| Standings response (columns name, id, decklist, wins, draws, losses) | 21 MB for 7 days, about 6 s. Holds `deckObj` with commanders and mainboard as name, Scryfall id and count |
| Rounds response (`rounds: [round, tables]`) | 2.8 MB for 7 days. A `Top N` round lists the players in the cut |
| Normalized standings, 7 days | 13 MB plain, 3.1 MB gzip |
| Largest single request that succeeds | 45 days; 60 days returns HTTP 500 |
| TopDeck.gg limit on the bulk search | 5 requests per minute |

One year is about 52 windows of 30 days, 2 requests each: about 15 minutes with 13 seconds between requests, about 1.1 GB received, about 160 MB gzip on disk.

## Global Constraints

- Library first: every function in `src/cedh_brain/` runs without a server or a browser.
- Discretion: TopDeck.gg's documented API only. Live requests happen only in Task 5 and when the owner reruns the script. Automated tests never contact a site.
- Requests to the bulk search stay under 5 per minute: at least 13 seconds between requests, and a `429` answer is honoured by waiting the `Retry-After` time once.
- The API key is read from `~/.config/cedh-brain/secrets.env` and is never printed or committed.
- Every printed result names its source and the snapshot's date range.
- Every field statistic shows its sample size. Fewer than 30 entries is labelled not enough data.
- ub-mode applies: failing test first, smallest change that passes, one commit per task.
- No placeholders, no stubs, no TODOs.

## Review Focus

1. A tournament dated in the future (a test event exists in the data) must not enter the snapshot. Pinned in Task 1.
2. Merging the same tournament twice must not double its entries. Pinned in Task 1.
3. An entry with no submitted deck counts as an entry and is left out of card statistics. Pinned in Tasks 1 and 3.
4. A `429` answer must slow the download, never drop a window silently. Pinned in Task 2.
5. A commander nobody ran must give empty results, not a division by zero. Pinned in Task 3.

6. A double-faced commander must be counted once under its front face, and the share of entries with a deck must be printed with the statistics. Pinned in Task 5.

---

### Task 1: Snapshot model and normalisation

**Files:**
- Create: `src/cedh_brain/snapshot.py`
- Create: `tests/test_snapshot.py`

**Interfaces:**
- Produces:
  - `Standing(player: str, player_id: str, wins: int, draws: int, losses: int, commanders: tuple[str, ...], cards: tuple[tuple[str, str, int], ...] | None)`. `cards` holds `(name, oracle_id, count)` or `None` when no deck was submitted.
  - `Tournament(tid: str, name: str, started_at: int, top_cut: int, standings: tuple[Standing, ...], cut_player_ids: frozenset[str])`
  - `is_complete(standing) -> bool`: a commander and exactly 100 cards including commanders.
  - `normalise(raw: list[dict], rounds_raw: list[dict] | None = None, *, now: int | None = None) -> list[Tournament]`
  - `to_records(tournaments) -> list[dict]`, `from_records(records: list[dict]) -> list[Tournament]`
  - `Snapshot(path)` with `tournaments()`, `merge(tournaments) -> int` (number added), `save()`, `span() -> tuple[int, int] | None`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_snapshot.py
import json
from pathlib import Path

from cedh_brain.snapshot import Snapshot, Standing, Tournament, from_records, is_complete, normalise, to_records

FIXTURES = Path(__file__).parent / "fixtures" / "topdeck"


def load(name):
    return json.loads((FIXTURES / name).read_text())


def kinnan_entry(wins=2, draws=1, losses=1):
    return Standing("Ana", "p1", wins, draws, losses, ("Kinnan, Bonder Prodigy",), (("Forest", "0c", 99),))


def test_normalise_reads_a_real_standings_response():
    by_tid = {t.tid: t for t in normalise(load("standings-sample.json"), now=1_800_000_000)}
    kinnan = by_tid["cdh-hobby-quest-5"]
    assert kinnan.top_cut == 4
    assert kinnan.standings[0].commanders == ("Kinnan, Bonder Prodigy",)
    assert kinnan.standings[0].cards[0][1]
    assert is_complete(kinnan.standings[0]) is False  # the saved sample keeps only the first 12 cards of each deck


def test_a_tournament_dated_after_now_is_left_out():
    raw = load("standings-sample.json")
    raw[0]["startDate"] = 1_900_000_000
    tids = {t.tid for t in normalise(raw, now=1_800_000_000)}
    assert raw[0]["TID"] not in tids
    assert len(tids) == len(raw) - 1


def test_cut_players_come_from_the_top_rounds():
    tournaments = normalise(load("standings-sample.json"), load("rounds-sample.json"), now=1_800_000_000)
    kinnan = next(t for t in tournaments if t.tid == "cdh-hobby-quest-5")
    in_cut = [s for s in kinnan.standings if s.player_id in kinnan.cut_player_ids]
    assert 0 < len(in_cut) <= kinnan.top_cut


def test_an_entry_with_no_submitted_deck_keeps_none_cards():
    raw = load("standings-sample.json")
    raw[0]["standings"][0].pop("deckObj")
    first = normalise(raw, now=1_800_000_000)[0].standings[0]
    assert first.cards is None
    assert is_complete(first) is False


def test_is_complete_needs_a_commander_and_100_cards():
    short = Standing("Bo", "p2", 0, 0, 0, ("Kinnan, Bonder Prodigy",), (("Forest", "0c", 98),))
    assert is_complete(kinnan_entry()) is True
    assert is_complete(short) is False


def test_merge_is_idempotent_by_tournament_id(tmp_path):
    path = tmp_path / "snapshot.jsonl.gz"
    snapshot = Snapshot(path)
    one = [Tournament("t1", "Weekly", 1_700_000_000, 0, (kinnan_entry(),), frozenset())]
    assert snapshot.merge(one) == 1
    assert snapshot.merge(one) == 0
    assert snapshot.merge(one + one) == 0
    snapshot.save()
    reloaded = Snapshot(path).tournaments()
    assert [t.tid for t in reloaded] == ["t1"]
    assert len(reloaded[0].standings) == 1


def test_records_round_trip(tmp_path):
    path = tmp_path / "s.jsonl.gz"
    cut = Tournament("t2", "Cup", 1_700_000_000, 4, (kinnan_entry(4, 0, 1),), frozenset({"p1"}))
    snapshot = Snapshot(path)
    snapshot.merge([cut])
    snapshot.save()
    assert Snapshot(path).tournaments()[0] == cut
    assert snapshot.span() == (1_700_000_000, 1_700_000_000)


def test_an_empty_snapshot_has_no_span(tmp_path):
    assert Snapshot(tmp_path / "none.jsonl.gz").span() is None
    assert to_records([]) == []
    assert from_records([]) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_snapshot.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.snapshot'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/snapshot.py
"""Tournament records saved locally in a small, normal form."""
from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

DECK_SIZE = 100


@dataclass(frozen=True)
class Standing:
    player: str
    player_id: str
    wins: int
    draws: int
    losses: int
    commanders: tuple[str, ...]
    cards: tuple[tuple[str, str, int], ...] | None


@dataclass(frozen=True)
class Tournament:
    tid: str
    name: str
    started_at: int
    top_cut: int
    standings: tuple[Standing, ...]
    cut_player_ids: frozenset[str]
    cut_known: bool = True


def is_complete(standing: Standing) -> bool:
    if standing.cards is None or not standing.commanders:
        return False
    return sum(count for _, _, count in standing.cards) + len(standing.commanders) == DECK_SIZE


def _standing(row: dict) -> Standing:
    deck = row.get("deckObj") or {}
    main = deck.get("Mainboard") or {}
    cards = tuple((name, data["id"], data["count"]) for name, data in main.items()) if deck else None
    return Standing(
        player=row.get("name", ""),
        player_id=row.get("id", ""),
        wins=row.get("wins") or 0,
        draws=row.get("draws") or 0,
        losses=row.get("losses") or 0,
        commanders=tuple((deck.get("Commanders") or {}).keys()),
        cards=cards,
    )


def _cut_ids(rounds: list[dict]) -> frozenset[str]:
    ids = set()
    for played in rounds:
        if not str(played.get("round", "")).lower().startswith("top"):
            continue
        for table in played.get("tables", []):
            for player in table.get("players", []):
                if player.get("id"):
                    ids.add(player["id"])
    return frozenset(ids)


def normalise(raw: list[dict], rounds_raw: list[dict] | None = None, *, now: int | None = None) -> list[Tournament]:
    rounds_by_tid = {item["TID"]: item.get("rounds") or [] for item in rounds_raw or []}
    tournaments = []
    for item in raw:
        started = item.get("startDate") or 0
        if now is not None and started > now:
            continue
        standings = tuple(_standing(row) for row in item.get("standings") or [])
        tournaments.append(
            Tournament(
                tid=item["TID"],
                name=item.get("tournamentName") or "",
                started_at=started,
                top_cut=item.get("topCut") or 0,
                standings=standings,
                cut_player_ids=_cut_ids(rounds_by_tid.get(item["TID"], [])),
            )
        )
    return tournaments


def to_records(tournaments: Iterable[Tournament]) -> list[dict]:
    records = []
    for tournament in tournaments:
        standings = []
        for standing in tournament.standings:
            standings.append(
                {
                    "player": standing.player,
                    "player_id": standing.player_id,
                    "wins": standing.wins,
                    "draws": standing.draws,
                    "losses": standing.losses,
                    "commanders": list(standing.commanders),
                    "cards": [list(card) for card in standing.cards] if standing.cards is not None else None,
                }
            )
        records.append(
            {
                "tid": tournament.tid,
                "name": tournament.name,
                "started_at": tournament.started_at,
                "top_cut": tournament.top_cut,
                "cut": sorted(tournament.cut_player_ids),
                "standings": standings,
            }
        )
    return records


def from_records(records: list[dict]) -> list[Tournament]:
    tournaments = []
    for record in records:
        standings = []
        for row in record["standings"]:
            cards = tuple((card[0], card[1], card[2]) for card in row["cards"]) if row["cards"] is not None else None
            standings.append(
                Standing(
                    player=row["player"],
                    player_id=row["player_id"],
                    wins=row["wins"],
                    draws=row["draws"],
                    losses=row["losses"],
                    commanders=tuple(row["commanders"]),
                    cards=cards,
                )
            )
        tournaments.append(
            Tournament(
                tid=record["tid"],
                name=record["name"],
                started_at=record["started_at"],
                top_cut=record["top_cut"],
                standings=tuple(standings),
                cut_player_ids=frozenset(record["cut"]),
            )
        )
    return tournaments


class Snapshot:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._by_tid: dict[str, Tournament] = {t.tid: t for t in self._read()}

    def _read(self) -> list[Tournament]:
        if not self.path.exists():
            return []
        with gzip.open(self.path, "rt", encoding="utf-8") as handle:
            return from_records([json.loads(line) for line in handle])

    def tournaments(self) -> list[Tournament]:
        return sorted(self._by_tid.values(), key=lambda t: (t.started_at, t.tid))

    def merge(self, tournaments: Iterable[Tournament]) -> int:
        added = 0
        for tournament in tournaments:
            if tournament.tid not in self._by_tid:
                self._by_tid[tournament.tid] = tournament
                added += 1
        return added

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8") as handle:
            for record in to_records(self.tournaments()):
                handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        temporary.replace(self.path)

    def span(self) -> tuple[int, int] | None:
        starts = [t.started_at for t in self._by_tid.values()]
        return (min(starts), max(starts)) if starts else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_snapshot.py`
Expected: PASS, `8 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/snapshot.py tests/test_snapshot.py tests/fixtures/topdeck
git commit -m "Add the tournament snapshot. Real records are normalised, future-dated events are left out and merging is idempotent, proven by eight tests on saved real responses."
```

---

### Task 2: Windowed TopDeck.gg query

**Files:**
- Modify: `src/cedh_brain/sources/topdeck.py`
- Modify: `tests/test_topdeck.py`

**Interfaces:**
- Consumes: `TopDeckClient` from plan 1, whose `search_tournaments` posts `last` and columns.
- Produces: `TopDeckClient.tournaments_between(start: int, end: int, *, with_rounds: bool = False) -> list[dict]` and `TopDeckClient.wait(seconds: float) -> None`. A `429` answer is retried once after waiting the `Retry-After` seconds, or 13 seconds when none is given.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_topdeck.py`:

```python
def test_window_query_posts_start_and_end():
    fetch = SavedResponse([])
    TopDeckClient("abc123", fetch).tournaments_between(1_700_000_000, 1_700_259_200)
    body = fetch.calls[0][2]
    assert body["start"] == 1_700_000_000
    assert body["end"] == 1_700_259_200
    assert "last" not in body
    assert "rounds" not in body


def test_window_query_can_ask_for_rounds():
    fetch = SavedResponse([])
    TopDeckClient("abc123", fetch).tournaments_between(1, 2, with_rounds=True)
    body = fetch.calls[0][2]
    assert body["rounds"] == ["round", "tables"]
    assert body["tables"] == ["table", "players", "winner", "status"]
    assert body["players"] == ["name", "id"]


def test_a_rate_limited_request_waits_and_is_retried_once(capsys):
    calls = []

    def limited(url, headers, body=None):
        calls.append(url)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 429, "slow down", {"Retry-After": "2"}, None)
        return b"[]"

    client = TopDeckClient("abc123", limited)
    client.wait = lambda seconds: print(f"waited {seconds}")
    assert client.tournaments_between(1, 2) == []
    assert len(calls) == 2
    assert "waited 2" in capsys.readouterr().out
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_topdeck.py`
Expected: FAIL with `AttributeError` for `tournaments_between`

- [ ] **Step 3: Write minimal implementation**

In `src/cedh_brain/sources/topdeck.py`, add `import time` and `import urllib.error` to the imports and add these module constants:

```python
ROUNDS_TABLES = ("table", "players", "winner", "status")
SECONDS_BETWEEN_REQUESTS = 13
```

Add these methods to `TopDeckClient`:

```python
    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def tournaments_between(self, start: int, end: int, *, with_rounds: bool = False) -> list[dict]:
        body: dict = {"game": GAME, "format": "EDH", "start": start, "end": end, "columns": list(COLUMNS)}
        if with_rounds:
            body.update(rounds=["round", "tables"], tables=list(ROUNDS_TABLES), players=["name", "id"])
        return self._query(body)

    def _query(self, body: dict) -> list[dict]:
        headers = {"Authorization": self.api_key, "Content-Type": "application/json", "User-Agent": USER_AGENT}
        payload = json.dumps(body).encode()
        try:
            data = json.loads(self.fetch(TOURNAMENTS_URL, headers, payload))
        except urllib.error.HTTPError as error:
            if error.code != 429:
                raise
            retry_after = error.headers.get("Retry-After") if error.headers else None
            self.wait(float(retry_after) if retry_after else SECONDS_BETWEEN_REQUESTS)
            data = json.loads(self.fetch(TOURNAMENTS_URL, headers, payload))
        if not isinstance(data, list):
            raise ValueError("TopDeck.gg returned something other than a list of tournaments.")
        return data
```

Change `search_tournaments` so it builds its body and ends with `return self._query(body)`, removing its own request and list check, so that one method makes every request.

- [ ] **Step 4: Run the whole suite**

Run: `uv run --with pytest pytest`
Expected: PASS, `70 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/sources/topdeck.py tests/test_topdeck.py
git commit -m "Query TopDeck.gg in date windows and honour its rate limit. Start and end replace one large request and a 429 answer is retried once after waiting, proven by three tests."
```

---

### Task 3: Field statistics

**Files:**
- Create: `src/cedh_brain/fieldstats.py`
- Create: `tests/test_fieldstats.py`

**Interfaces:**
- Consumes: `Snapshot`, `Tournament`, `Standing`, `is_complete` from Task 1.
- Produces:
  - `EntryStats(entries: int, wins: int, draws: int, losses: int, top_cuts: int, expected_top_cuts: float)`
  - `commander_entries(snapshot, commander) -> list[tuple[Tournament, Standing]]`
  - `entry_stats(pairs) -> EntryStats | None`: `None` for no entries. `expected_top_cuts` sums `top_cut / field_size` over entries in tournaments with a cut.
  - `win_rate(stats) -> float | None`: `wins / (wins + draws + losses)`
  - `conversion_rate(stats) -> float | None`: `top_cuts / entries`
  - `conversion_score(stats) -> float | None`: `100 * top_cuts / expected_top_cuts`
  - `play_rate(snapshot, commander, card) -> tuple[int, int]`: entries with the card, entries with a complete deck
  - `meta_share(snapshot, commander) -> float`
  - `is_reliable(entries) -> bool`: 30 entries or more

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_fieldstats.py
from cedh_brain.fieldstats import (
    EntryStats,
    commander_entries,
    conversion_rate,
    conversion_score,
    entry_stats,
    is_reliable,
    meta_share,
    play_rate,
    win_rate,
)
from cedh_brain.snapshot import Snapshot, Standing, Tournament

KINNAN = "Kinnan, Bonder Prodigy"
OTHER = "Tymna the Weaver"


def standing(player, commander, wins=0, draws=0, losses=0, cards=(("Forest", "0c", 99),)):
    return Standing(player, player, wins, draws, losses, (commander,), cards)


def tournament(tid, standings, top_cut=0, cut=()):
    return Tournament(tid, tid, 1_700_000_000, top_cut, tuple(standings), frozenset(cut))


def test_entry_stats_add_up_games_and_top_cuts():
    pairs = [
        (tournament("t1", [standing("a", KINNAN), standing("b", KINNAN)], 4, {"a"}), standing("a", KINNAN, 3, 1, 0)),
        (tournament("t2", [standing("a", KINNAN), standing("b", KINNAN)], 4, {"b"}), standing("b", KINNAN, 1, 0, 3)),
    ]
    assert entry_stats(pairs) == EntryStats(entries=2, wins=4, draws=1, losses=3, top_cuts=2, expected_top_cuts=4.0)


def test_expected_top_cuts_count_only_tournaments_with_a_cut():
    field = [standing("a", KINNAN), standing("b", OTHER), standing("c", OTHER), standing("d", OTHER)]
    pairs = [(tournament("t1", field, 2), standing("a", KINNAN))]
    assert entry_stats(pairs).expected_top_cuts == 0.5


def test_win_rate_counts_draws_in_the_denominator():
    assert win_rate(EntryStats(1, 2, 1, 1, 0, 0.0)) == 0.5


def test_rates_are_none_instead_of_dividing_by_zero():
    empty = EntryStats(0, 0, 0, 0, 0, 0.0)
    assert win_rate(empty) is None
    assert conversion_rate(empty) is None
    assert conversion_score(EntryStats(5, 0, 0, 0, 1, 0.0)) is None


def test_rates_use_their_stated_formulas():
    stats = EntryStats(10, 4, 1, 5, 3, 2.5)
    assert conversion_rate(stats) == 0.3
    assert conversion_score(stats) == 120.0


def test_commander_entries_and_play_rate_from_a_snapshot(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    full = standing("a", KINNAN)
    with_card = Standing("b", "b", 0, 0, 0, (KINNAN,), (("Forest", "0c", 98), ("Sol Ring", "id", 1)))
    no_deck = Standing("c", "c", 0, 0, 0, (KINNAN,), None)
    snapshot.merge([tournament("t1", [full, with_card, no_deck, standing("d", OTHER)])])
    assert len(commander_entries(snapshot, KINNAN)) == 3
    assert play_rate(snapshot, KINNAN, "Sol Ring") == (1, 2)
    assert meta_share(snapshot, KINNAN) == 0.75


def test_a_commander_nobody_ran_has_no_entries(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    assert commander_entries(snapshot, KINNAN) == []
    assert entry_stats([]) is None
    assert meta_share(snapshot, KINNAN) == 0.0


def test_reliability_needs_30_entries():
    assert is_reliable(29) is False
    assert is_reliable(30) is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_fieldstats.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.fieldstats'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/fieldstats.py
"""Field statistics computed from the local tournament snapshot.

Formulas, stated once:
- an entry is one player's standings row in one tournament;
- win rate = wins / (wins + draws + losses), so draws count in the denominator;
- conversion rate = top cuts / entries, where a top cut is the player appearing in a "Top N" round;
- conversion score = 100 * top cuts / expected top cuts, where each entry in a tournament with a
  cut adds top_cut_size / field_size to the expected count;
- play rate = entries running the card / entries with a complete 100-card deck;
- meta share = entries running the commander / all entries.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from cedh_brain.snapshot import Snapshot, Standing, Tournament, is_complete

RELIABLE_ENTRIES = 30


@dataclass(frozen=True)
class EntryStats:
    entries: int
    wins: int
    draws: int
    losses: int
    top_cuts: int
    expected_top_cuts: float
    cut_unknown: int = 0


def commander_entries(snapshot: Snapshot, commander: str) -> list[tuple[Tournament, Standing]]:
    return [
        (tournament, standing)
        for tournament in snapshot.tournaments()
        for standing in tournament.standings
        if commander in standing.commanders
    ]


def entry_stats(pairs: Iterable[tuple[Tournament, Standing]]) -> EntryStats | None:
    pairs = list(pairs)
    if not pairs:
        return None
    known = [pair for pair in pairs if pair[0].cut_known]
    expected = sum(
        tournament.top_cut / len(tournament.standings)
        for tournament, _ in known
        if tournament.top_cut and tournament.standings
    )
    return EntryStats(
        entries=len(pairs),
        wins=sum(standing.wins for _, standing in pairs),
        draws=sum(standing.draws for _, standing in pairs),
        losses=sum(standing.losses for _, standing in pairs),
        top_cuts=sum(1 for tournament, standing in known if standing.player_id in tournament.cut_player_ids),
        cut_unknown=len(pairs) - len(known),
        expected_top_cuts=expected,
    )


def win_rate(stats: EntryStats) -> float | None:
    games = stats.wins + stats.draws + stats.losses
    return stats.wins / games if games else None


def conversion_rate(stats: EntryStats) -> float | None:
    return stats.top_cuts / stats.entries if stats.entries else None


def conversion_score(stats: EntryStats) -> float | None:
    return 100 * stats.top_cuts / stats.expected_top_cuts if stats.expected_top_cuts else None


def play_rate(snapshot: Snapshot, commander: str, card: str) -> tuple[int, int]:
    complete = [standing for _, standing in commander_entries(snapshot, commander) if is_complete(standing)]
    with_card = sum(1 for standing in complete if card in {name for name, _, _ in standing.cards or ()})
    return with_card, len(complete)


def meta_share(snapshot: Snapshot, commander: str) -> float:
    entries = [standing for tournament in snapshot.tournaments() for standing in tournament.standings]
    if not entries:
        return 0.0
    return sum(1 for standing in entries if commander in standing.commanders) / len(entries)


def is_reliable(entries: int) -> bool:
    return entries >= RELIABLE_ENTRIES
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_fieldstats.py`
Expected: PASS, `8 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/fieldstats.py tests/test_fieldstats.py
git commit -m "Add field statistics with stated formulas and sample sizes. Draw handling and expected top cuts are explicit and empty sets give None, proven by eight tests."
```

---

### Task 4: Download and comparison scripts

**Files:**
- Create: `src/cedh_brain/windows.py`
- Create: `scripts/__init__.py` (empty)
- Create: `scripts/topdeck_fetch.py`
- Create: `scripts/topdeck_compare.py`
- Create: `tests/test_windows.py`
- Create: `tests/test_compare_script.py`

**Interfaces:**
- Consumes: `tournaments_between` and `wait` (Task 2), `normalise` and `Snapshot` (Task 1), `load_secret` and `data_dir` (plan 1), the statistics of Task 3.
- Produces:
  - `windows.unix_days_ago(days: int, now: int | None = None) -> int`
  - `windows.split(start: int, end: int, days: int = 30) -> list[tuple[int, int]]`: consecutive windows covering `[start, end)`
  - `topdeck_fetch.fetch_snapshot(client, path, *, days, window_days, now=None) -> dict` and `main()`: `uv run python scripts/topdeck_fetch.py --days 365 [--window-days 30] [--out PATH]`
  - `topdeck_compare.report(path, commander, *, reference_entries=None, reference_days=None)` and `main()`: `uv run python scripts/topdeck_compare.py --commander NAME [--reference-entries N --reference-days D]`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_windows.py
from cedh_brain.windows import split, unix_days_ago  # one day is 86400 seconds


def test_windows_are_consecutive_and_cover_the_range():
    day = 86400
    assert split(0, 100 * day, 30) == [(0, 30 * day), (30 * day, 60 * day), (60 * day, 90 * day), (90 * day, 100 * day)]


def test_a_single_short_window():
    assert split(0, 10, 30) == [(0, 10)]


def test_unix_days_ago():
    assert unix_days_ago(365, now=1_800_000_000) == 1_800_000_000 - 365 * 86400
```

```python
# tests/test_compare_script.py
import io
from contextlib import redirect_stdout

from cedh_brain.snapshot import Snapshot, Standing, Tournament
from scripts import topdeck_compare

KINNAN = "Kinnan, Bonder Prodigy"


def saved(tmp_path, tournaments):
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge(tournaments)
    snapshot.save()
    return path


def test_compare_prints_statistics_with_sample_sizes(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    cut = frozenset(f"p{i}" for i in range(3))
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 4, standings, cut)])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    text = out.getvalue()
    assert "entries: 30" in text
    assert "not enough data" not in text
    assert "Data provided by TopDeck.gg" in text


def test_compare_labels_a_small_sample(tmp_path):
    one = Standing("p0", "p0", 0, 0, 0, (KINNAN,), (("Forest", "0c", 99),))
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 0, (one,), frozenset())])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN)
    assert "not enough data" in out.getvalue()


def test_compare_says_not_comparable_when_the_snapshot_is_shorter(tmp_path):
    path = saved(tmp_path, [Tournament("t1", "Cup", 1_700_000_000, 0, (), frozenset())])
    out = io.StringIO()
    with redirect_stdout(out):
        topdeck_compare.report(path, KINNAN, reference_entries=3273, reference_days=180)
    assert "not comparable" in out.getvalue()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_windows.py tests/test_compare_script.py`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/windows.py
"""Date windows for bulk downloads."""
from __future__ import annotations

import time

DAY_SECONDS = 86400


def unix_days_ago(days: int, now: int | None = None) -> int:
    current = now if now is not None else int(time.time())
    return current - days * DAY_SECONDS


def split(start: int, end: int, days: int = 30) -> list[tuple[int, int]]:
    size = days * DAY_SECONDS
    windows = []
    cursor = start
    while cursor < end:
        stop = min(cursor + size, end)
        windows.append((cursor, stop))
        cursor = stop
    return windows
```

```python
# scripts/topdeck_fetch.py
"""Save tournament records from TopDeck.gg in a local snapshot, one date window at a time."""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from cedh_brain.config import data_dir, load_secret
from cedh_brain.snapshot import Snapshot, is_complete, normalise
from cedh_brain.sources.topdeck import SECONDS_BETWEEN_REQUESTS, TopDeckClient
from cedh_brain.windows import split, unix_days_ago

ATTRIBUTION = "Data provided by TopDeck.gg"


def fetch_snapshot(client: TopDeckClient, path: Path, *, days: int, window_days: int, now: int | None = None) -> dict:
    end = now if now is not None else int(time.time())
    start = unix_days_ago(days, now=end)
    snapshot = Snapshot(path)
    requests = 0
    tournaments_received = 0
    started = time.monotonic()
    for window_start, window_end in split(start, end, window_days):
        standings_raw = client.tournaments_between(window_start, window_end)
        client.wait(SECONDS_BETWEEN_REQUESTS)
        rounds_raw = client.tournaments_between(window_start, window_end, with_rounds=True)
        requests += 2
        tournaments_received += len(standings_raw) + len(rounds_raw)
        snapshot.merge(normalise(standings_raw, rounds_raw, now=end))
        snapshot.save()
    tournaments = snapshot.tournaments()
    standings = [standing for tournament in tournaments for standing in tournament.standings]
    return {
        "requests": requests,
        "tournaments received": tournaments_received,
        "seconds": round(time.monotonic() - started),
        "bytes on disk": path.stat().st_size,
        "tournaments": len(tournaments),
        "entries": len(standings),
        "entries with a complete deck": sum(1 for standing in standings if is_complete(standing)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--window-days", type=int, default=30)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    path = Path(args.out) if args.out else data_dir() / "topdeck" / "snapshot.jsonl.gz"
    client = TopDeckClient(load_secret("TOPDECK_API_KEY"))
    summary = fetch_snapshot(client, path, days=args.days, window_days=args.window_days)
    for name, value in summary.items():
        print(f"{name}: {value}")
    print(ATTRIBUTION)


if __name__ == "__main__":
    main()
```

```python
# scripts/topdeck_compare.py
"""Print field statistics for one commander from the local snapshot and compare with a saved page."""
from __future__ import annotations

import argparse
from pathlib import Path

from cedh_brain.config import data_dir
from cedh_brain.fieldstats import (
    commander_entries,
    conversion_rate,
    conversion_score,
    entry_stats,
    is_reliable,
    meta_share,
    win_rate,
)
from cedh_brain.snapshot import Snapshot
from cedh_brain.windows import DAY_SECONDS

ATTRIBUTION = "Data provided by TopDeck.gg"


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def report(
    path: Path,
    commander: str,
    *,
    reference_entries: int | None = None,
    reference_days: int | None = None,
) -> None:
    snapshot = Snapshot(path)
    span = snapshot.span()
    print(f"snapshot: {len(snapshot.tournaments())} tournaments, from {span[0] if span else 0} to {span[1] if span else 0}")
    stats = entry_stats(commander_entries(snapshot, commander))
    if stats is None:
        print(f"{commander}: no entries in this snapshot")
    else:
        note = "" if is_reliable(stats.entries) else " (not enough data to be reliable)"
        print(f"entries: {stats.entries}{note}")
        print(f"meta share: {_percent(meta_share(snapshot, commander))}")
        print(f"win rate: {_percent(win_rate(stats))}")
        print(f"conversion rate: {_percent(conversion_rate(stats))}")
        score = conversion_score(stats)
        print(f"conversion score: {'n/a' if score is None else round(score, 1)}")
    if reference_entries is not None and reference_days is not None:
        covered_days = 0 if span is None else (span[1] - span[0]) // DAY_SECONDS
        if covered_days < reference_days:
            print(f"not comparable: the snapshot covers {covered_days} days, the reference {reference_days} days")
        else:
            since = span[1] - reference_days * DAY_SECONDS
            ours = entry_stats([pair for pair in commander_entries(snapshot, commander) if pair[0].started_at >= since])
            print(f"last {reference_days} days: {ours.entries if ours else 0} entries; reference {reference_entries}; difference {(ours.entries if ours else 0) - reference_entries:+d}")
    print(ATTRIBUTION)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commander", required=True)
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--reference-entries", type=int)
    parser.add_argument("--reference-days", type=int)
    args = parser.parse_args()
    path = Path(args.snapshot) if args.snapshot else data_dir() / "topdeck" / "snapshot.jsonl.gz"
    report(path, args.commander, reference_entries=args.reference_entries, reference_days=args.reference_days)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run the whole suite**

Run: `uv run --with pytest pytest`
Expected: PASS, `84 passed`

- [ ] **Step 5: Commit**

```bash
git rm -q scripts/topdeck_check.py
git add src/cedh_brain/windows.py scripts/topdeck_fetch.py scripts/topdeck_compare.py scripts/__init__.py tests/test_windows.py tests/test_compare_script.py
git commit -m "Add the windowed download and the comparison script. Windows are consecutive, a small sample is labelled and a short snapshot is reported as not comparable, proven by six tests."
```

---

### Task 5: Commander names, coverage and selection bias

Entries that submitted no deck have no commander anywhere in the data (0 of 737 in a 3-day sample also appeared in the rounds data). Commander and card statistics therefore cover entries with a submitted deck only. This task makes that coverage visible and measures how different the covered entries are from all entries. It also writes commander names in one form: TopDeck.gg's rounds data joins partners with " / " and shortens double-faced cards to the front face, while the deck data lists full names.

**Files:**
- Modify: `src/cedh_brain/snapshot.py`
- Modify: `src/cedh_brain/fieldstats.py`
- Modify: `scripts/topdeck_fetch.py`, `scripts/topdeck_compare.py`
- Modify: `tests/test_snapshot.py`, `tests/test_fieldstats.py`

**Interfaces:**
- Produces:
  - `snapshot.front_face(name: str) -> str`: the text before ` // `, and the whole name when there is none. `normalise` stores commander names in this form.
  - `fieldstats.coverage(snapshot) -> dict` with keys `entries`, `with a deck`, `share`.
  - `fieldstats.selection_gap(snapshot) -> dict | None`: for tournaments with a top cut, the win rate and conversion of entries with a complete deck and of all entries. `None` when such tournaments have no complete entry.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_snapshot.py` (`front_face` joins its import list):

```python
def test_commander_names_keep_the_front_face():
    assert front_face("Etali, Primal Conqueror // Etali, Primal Sickness") == "Etali, Primal Conqueror"
    assert front_face("Kinnan, Bonder Prodigy") == "Kinnan, Bonder Prodigy"


def test_normalise_keeps_the_front_face_of_a_double_faced_commander():
    raw = load("standings-sample.json")
    raw[0]["standings"][0]["deckObj"]["Commanders"] = {"Ral, Monsoon Mage // Ral, Leyline Prodigy": {"id": "x", "count": 1}}
    assert normalise(raw, now=1_800_000_000)[0].standings[0].commanders == ("Ral, Monsoon Mage",)
```

Append to `tests/test_fieldstats.py` (`coverage` and `selection_gap` join its import list):

```python
def test_coverage_counts_entries_with_a_complete_deck(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    bare = Standing("b", "b", 0, 0, 0, (), None)
    snapshot.merge([tournament("t1", [standing("a", KINNAN), bare])])
    assert coverage(snapshot) == {"entries": 2, "with a deck": 1, "share": 0.5}


def test_selection_gap_compares_covered_entries_with_all_entries_in_cut_tournaments(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    covered = standing("a", KINNAN, 3, 0, 1)
    bare = Standing("b", "b", 0, 0, 0, (), None)
    snapshot.merge(
        [
            tournament("t1", [covered, bare], 4, {"a"}),
            tournament("t2", [standing("c", OTHER)]),
        ]
    )
    assert selection_gap(snapshot) == {
        "covered win rate": 0.75,
        "all entries win rate": 0.75,
        "covered conversion": 1.0,
        "all entries conversion": 0.5,
    }


def test_selection_gap_is_none_without_a_cut_tournament(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    snapshot.merge([tournament("t1", [standing("a", KINNAN)])])
    assert selection_gap(snapshot) is None
```

Append to `tests/test_fieldstats.py`:

```python
def test_a_cut_that_was_not_reported_is_unknown_not_a_miss(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    unreported = Tournament("t1", "Cup", 1_700_000_000, 4, (standing("a", KINNAN),), frozenset(), cut_known=False)
    snapshot.merge([unreported])
    stats = entry_stats(commander_entries(snapshot, KINNAN))
    assert stats.expected_top_cuts == 0.0
    assert stats.top_cuts == 0
    assert stats.cut_unknown == 1
    assert conversion_score(stats) is None
```

```python
def test_conversion_rate_leaves_unknown_cuts_out_of_its_denominator(tmp_path):
    stats = EntryStats(entries=4, wins=0, draws=0, losses=0, top_cuts=1, expected_top_cuts=1.0, cut_unknown=2)
    assert conversion_rate(stats) == 0.5
    assert conversion_rate(EntryStats(2, 0, 0, 0, 0, 0.0, 2)) is None


def test_selection_gap_leaves_out_tournaments_with_an_unknown_cut(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    unreported = Tournament("t1", "Cup", 1_700_000_000, 4, (standing("a", KINNAN),), frozenset(), cut_known=False)
    reported = Tournament("t2", "Cup", 1_700_000_100, 4, (standing("b", KINNAN, 1, 0, 0),), frozenset({"b"}))
    snapshot.merge([unreported, reported])
    assert selection_gap(snapshot) == {
        "covered win rate": 1.0,
        "all entries win rate": 1.0,
        "covered conversion": 1.0,
        "all entries conversion": 1.0,
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_snapshot.py tests/test_fieldstats.py`
Expected: FAIL with `ImportError` for `front_face`

- [ ] **Step 3: Write minimal implementation**

In `src/cedh_brain/snapshot.py`, add and use in `_standing`:

```python
def front_face(name: str) -> str:
    return name.split(" // ")[0].strip()
```

```python
        commanders=tuple(front_face(name) for name in (deck.get("Commanders") or {}).keys()),
```

In `src/cedh_brain/fieldstats.py`, add:

```python
def coverage(snapshot: Snapshot) -> dict:
    entries = [standing for tournament in snapshot.tournaments() for standing in tournament.standings]
    with_deck = sum(1 for standing in entries if is_complete(standing))
    return {"entries": len(entries), "with a deck": with_deck, "share": with_deck / len(entries) if entries else 0.0}


def _cut_rates(pairs: list[tuple[Tournament, Standing]]) -> dict:
    games = sum(s.wins + s.draws + s.losses for _, s in pairs)
    wins = sum(s.wins for _, s in pairs)
    cuts = sum(1 for t, s in pairs if s.player_id in t.cut_player_ids)
    return {"win rate": wins / games if games else None, "conversion": cuts / len(pairs)}


def selection_gap(snapshot: Snapshot) -> dict | None:
    in_cut_tournaments = [
        (tournament, standing)
        for tournament in snapshot.tournaments()
        if tournament.top_cut
        for standing in tournament.standings
    ]
    covered = [pair for pair in in_cut_tournaments if is_complete(pair[1])]
    if not in_cut_tournaments or not covered:
        return None
    theirs, ours = _cut_rates(in_cut_tournaments), _cut_rates(covered)
    return {
        "covered win rate": ours["win rate"],
        "all entries win rate": theirs["win rate"],
        "covered conversion": ours["conversion"],
        "all entries conversion": theirs["conversion"],
    }
```

A tournament that declares a top cut but has no `Top N` round in the rounds data leaves the cut unknown. Such entries are counted in `cut_unknown` and left out of the expected and actual top-cut counts, so a missing report is never read as a missed cut.

In `src/cedh_brain/snapshot.py`:

- in `normalise`, read `rounds = rounds_by_tid.get(item["TID"], [])`, set `has_top_round` to whether any round name starts with `top` (lower case), and pass `cut_known=(item.get("topCut") or 0) == 0 or has_top_round` to `Tournament`;
- in `to_records`, add `"cut_known": tournament.cut_known`;
- in `from_records`, pass `cut_known=record.get("cut_known", True)`.

In `src/cedh_brain/fieldstats.py`:

```python
    known = [pair for pair in pairs if pair[0].cut_known]
```

Use `known` instead of `pairs` for `expected_top_cuts` and for `top_cuts`, and add `cut_unknown=len(pairs) - len(known)` to the returned `EntryStats`. `EntryStats` gains a last field `cut_unknown: int = 0`.

Unknown cuts stay out of the rates too. Change `conversion_rate` to divide by `stats.entries - stats.cut_unknown` and return `None` when that is 0:

```python
def conversion_rate(stats: EntryStats) -> float | None:
    known = stats.entries - stats.cut_unknown
    return stats.top_cuts / known if known else None
```

In `selection_gap`, use only tournaments with `cut_known` true, so an unreported cut is not counted as a miss there either.

In `scripts/topdeck_fetch.py`, add `"coverage share"` to the returned summary with the value `coverage(snapshot)["share"]` and import `coverage`.

In `scripts/topdeck_compare.py`, print these two lines after the `snapshot:` line (import `coverage` and `selection_gap`):

```python
    print(f"coverage: {100 * coverage(snapshot)['share']:.1f}% of entries have a complete deck")
    print(f"selection gap: {selection_gap(snapshot)}")
```

- [ ] **Step 4: Run the whole suite**

Run: `uv run --with pytest pytest`
Expected: PASS, `92 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/snapshot.py src/cedh_brain/fieldstats.py scripts/topdeck_fetch.py scripts/topdeck_compare.py tests/test_snapshot.py tests/test_fieldstats.py
git commit -m "Report deck coverage and the gap between covered and all entries, and write commander names in one form. Proven by eight tests."
```

### Task 6: Read-only page

A local page to look at the snapshot without the editing features of build step 8. Standard library only: `http.server` serves one page and two JSON endpoints, and the page is plain HTML and JavaScript with no framework.

**Files:**
- Create: `src/cedh_brain/page.py`
- Create: `src/cedh_brain/server.py`
- Create: `scripts/serve.py`
- Create: `tests/test_page.py`

**Interfaces:**
- Produces:
  - `page.summary_data(snapshot: Snapshot) -> dict`: tournaments, span, coverage, selection gap.
  - `page.commander_data(snapshot: Snapshot, commander: str, limit: int = 20) -> dict | None`: `None` when the commander has no entries; otherwise the statistics and the most played cards, each with the number of entries running it over the complete decks, and a `reliable` flag.
  - `server.create_server(snapshot_path: Path, port: int = 0) -> http.server.ThreadingHTTPServer`, serving `/` (the page), `/api/summary` and `/api/commander?name=...`.
  - `scripts/serve.py`: `uv run python scripts/serve.py [--snapshot PATH] [--port 8765]`, which prints the URL and serves until interrupted.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_page.py
import json
import threading
import urllib.request
from pathlib import Path

from cedh_brain.page import commander_data, summary_data
from cedh_brain.server import create_server
from cedh_brain.snapshot import Snapshot, Standing, Tournament

KINNAN = "Kinnan, Bonder Prodigy"


def snapshot_at(tmp_path):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),)) for i in range(30)
    )
    cut = frozenset(f"p{i}" for i in range(3))
    path = tmp_path / "s.jsonl.gz"
    snapshot = Snapshot(path)
    snapshot.merge([Tournament("t1", "Cup", 1_700_000_000, 4, standings, cut)])
    snapshot.save()
    return path


def test_summary_data_reports_tournaments_and_coverage(tmp_path):
    snapshot = Snapshot(snapshot_at(tmp_path))
    data = summary_data(snapshot)
    assert data["tournaments"] == 1
    assert data["coverage"]["with a deck"] == 30


def test_commander_data_lists_card_play_rates(tmp_path):
    data = commander_data(Snapshot(snapshot_at(tmp_path)), KINNAN)
    assert data["reliable"] is True and data["entries"] == 30
    assert data["cards"][0] == {"name": "Forest", "with": 30, "of": 30}
    assert data["win rate"] == 50.0


def test_commander_data_is_none_for_an_unknown_commander(tmp_path):
    assert commander_data(Snapshot(snapshot_at(tmp_path)), "Tymna the Weaver") is None


def test_the_server_serves_the_page_and_the_endpoints(tmp_path):
    path = snapshot_at(tmp_path)
    server = create_server(path, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        page = urllib.request.urlopen(base).read().decode()
        assert "cedh" in page
        summary = json.loads(urllib.request.urlopen(base + "/api/summary").read())
        assert summary["tournaments"] == 1
        commander = json.loads(urllib.request.urlopen(base + "/api/commander?name=Kinnan%2C%20Bonder%20Prodigy").read())
        assert commander["entries"] == 30
    finally:
        server.shutdown()
        server.server_close()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_page.py`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Write minimal implementation**

`page.py`:

```python
# src/cedh_brain/page.py
"""Data for the read-only page."""
from __future__ import annotations

from collections import Counter

from cedh_brain.fieldstats import (
    commander_entries,
    conversion_rate,
    conversion_score,
    coverage,
    entry_stats,
    is_reliable,
    meta_share,
    selection_gap,
    win_rate,
)
from cedh_brain.snapshot import Snapshot, is_complete


def _rate(value: float | None) -> float | None:
    return None if value is None else round(100 * value, 1)


def summary_data(snapshot: Snapshot) -> dict:
    return {
        "tournaments": len(snapshot.tournaments()),
        "span": snapshot.span(),
        "coverage": coverage(snapshot),
        "selection gap": selection_gap(snapshot),
    }


def commander_data(snapshot: Snapshot, commander: str, limit: int = 20) -> dict | None:
    pairs = commander_entries(snapshot, commander)
    stats = entry_stats(pairs)
    if stats is None:
        return None
    complete = [standing for _, standing in pairs if is_complete(standing)]
    counts = Counter(
        name for standing in complete for name, _, _ in (standing.cards or ())
    )
    cards = [
        {"name": name, "with": count, "of": len(complete)}
        for name, count in counts.most_common(limit)
    ]
    return {
        "commander": commander,
        "entries": stats.entries,
        "reliable": is_reliable(stats.entries),
        "win rate": _rate(win_rate(stats)),
        "conversion rate": _rate(conversion_rate(stats)),
        "conversion score": None if conversion_score(stats) is None else round(conversion_score(stats), 1),
        "meta share": _rate(meta_share(snapshot, commander)),
        "cards": cards,
    }
```

```python
def test_summary_data_reports_tournaments_and_coverage(tmp_path):
    snapshot = Snapshot(snapshot_at(tmp_path))
    data = summary_data(snapshot)
    assert data["tournaments"] == 1
    assert data["coverage"]["with a deck"] == 30
```

`server.py`:

```python
# src/cedh_brain/server.py
"""Serve the read-only page and its two JSON endpoints over local HTTP."""
from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cedh_brain.page import commander_data, summary_data
from cedh_brain.snapshot import Snapshot

PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>cEDH brain</title></head>
<body>
<h1>cEDH brain</h1>
<p id="summary"></p>
<form id="form"><input id="commander" placeholder="Commander name"><button>Show</button></form>
<pre id="result"></pre>
<script>
const form = document.getElementById("form");
const summary = document.getElementById("summary");
const result = document.getElementById("result");
fetch("/api/summary").then(r => r.json()).then(d => {
  summary.textContent = JSON.stringify(d, null, 2);
});
form.onsubmit = e => {
  e.preventDefault();
  const name = document.getElementById("commander").value;
  fetch("/api/commander?name=" + encodeURIComponent(name))
    .then(r => r.json())
    .then(d => { result.textContent = JSON.stringify(d, null, 2); });
};
</script>
</body></html>"""


class Handler(BaseHTTPRequestHandler):
    snapshot: Snapshot

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/":
            self._json(False, PAGE.encode(), "text/html; charset=utf-8")
        elif parsed.path == "/api/summary":
            self._json(True, json.dumps(summary_data(self.snapshot)).encode(), "application/json")
        elif parsed.path == "/api/commander":
            name = urllib.parse.parse_qs(parsed.query).get("name", [""])[0]
            self._json(True, json.dumps(commander_data(self.snapshot, name)).encode(), "application/json")
        else:
            self.send_response(404)
            self.end_headers()

    def _json(self, header: bool, body: bytes, content_type: str) -> None:
        self.send_response(200)
        if header:
            self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


def create_server(snapshot_path: Path, port: int = 0) -> ThreadingHTTPServer:
    handler = type("Bound", (Handler,), {"snapshot": Snapshot(snapshot_path)})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)
```

`scripts/serve.py`:

```python
# scripts/serve.py
"""Serve the read-only page locally."""
from __future__ import annotations

import argparse
from pathlib import Path

from cedh_brain.config import data_dir
from cedh_brain.server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default=None)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    path = Path(args.snapshot) if args.snapshot else data_dir() / "topdeck" / "snapshot.jsonl.gz"
    server = create_server(path, args.port)
    host, port = server.server_address
    print(f"serving at http://{host}:{port} from {path}")
    server.serve_forever()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run the whole suite**

Run: `uv run --with pytest pytest`
Expected: PASS, `96 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/page.py src/cedh_brain/server.py scripts/serve.py tests/test_page.py
git commit -m "Add a read-only page and its server, showing snapshot coverage and one commander's field statistics with card play rates."
```

> Testing note: the page is covered by a server test that reads the served HTML and endpoints, since the full browser test arrives with the editing page in a later plan.

### Task 7: Quality gates and the one-year download

**Files:**
- Modify: `docs/recon/2026-12-09-source-recon.md`

**Interfaces:**
- Consumes: everything above.
- Produces: gate results and the recorded result of the live download.

- [ ] **Step 1: Fetch the quality tools**

`.tools/` was removed with the plan 1 worktree. Recreate it:

```bash
mkdir -p .tools
git clone --depth 1 https://github.com/unclebob/crapper .tools/crapper
git clone --depth 1 https://github.com/unclebob/dryer .tools/dryer
git clone --depth 1 https://github.com/unclebob/mutator .tools/mutator
```

- [ ] **Step 2: Run the three gates**

```bash
.tools/crapper/crapper --no-coverage --threshold 10 src/cedh_brain
.tools/dryer/dryer --threshold 0.8 src/cedh_brain
.tools/mutator/mutator --test-command "uv run --with pytest pytest -q" src/cedh_brain/fieldstats.py
```

Expected: worst complexity score under 10, no duplication reported, every mutant killed. A gate that cannot run is recorded as not run, never as passed.

- [ ] **Step 3: Run the live download**

This is the only step that contacts TopDeck.gg. It makes about 104 requests over about 25 minutes, with 13 seconds between requests.

```bash
uv run python scripts/topdeck_fetch.py --days 365
```

Expected: printed counts ending with tournaments, entries and entries with a complete deck, then `Data provided by TopDeck.gg`. A rerun fetches every window again and adds only tournaments not already saved.

- [ ] **Step 4: Compare with the saved page**

```bash
uv run python scripts/topdeck_compare.py --commander "Kinnan, Bonder Prodigy" --reference-entries 3273 --reference-days 180
```

The reference number is the entry count shown on cedh.io's public sample page on 2026-12-09 for its default six-month view. Expected: the count over the last 180 days and the difference. If the difference is larger than 10 percent of the reference, record it and do not call the numbers reproduced.

- [ ] **Step 5: Record the results**

Add a section "Plan 2 live download" to `docs/recon/2026-12-09-source-recon.md` with: requests made, seconds, bytes on disk, tournaments, entries, entries with a complete deck, the Kinnan comparison, and the gate results.

- [ ] **Step 6: Commit**

```bash
git add docs/recon/2026-12-09-source-recon.md
git commit -m "Record the one-year tournament download and its check against a saved page."
```

## Owner requirement added during plan 2 execution

Kinnan is only the first test case. The owner wants to compare any deck they make or put up for comparison, so later plans must not assume one commander or one owned deck:

- Statistics and comparison take a commander by name (plan 2 scripts and page already do: `--commander`, `/api/commander?name=`).
- Plan 3 onwards: any imported deck (link or pasted text) can be the deck under study, and the "other deck" is any second deck, not only same-commander top cuts from one hard-wired commander.
- Plan 5 (editing page): "only the owner's deck is editable" becomes "any deck the owner marks as theirs is editable", several allowed.
- Decks come from two places: ones the owner builds in the tool and ones imported from Moxfield (plan 1 already imports Moxfield and Archidekt links). Saving decks locally, with versions, is planned for plan 5 and is not part of plan 2.
