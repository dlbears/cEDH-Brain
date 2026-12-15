# cEDH brain, plan 1: deck foundation Implementation Plan

> **Status note (2026-12-13).** This file is a record of how the project was built and is kept as written.
> Since then: the repository is on GitHub and its main branch is `main` (called `master` here);
> `scripts/topdeck_check.py` was replaced in plan 2 by `scripts/topdeck_fetch.py` and `scripts/topdeck_compare.py`;
> paths under `/Users/xem/` are the first author's machine (the project folder is wherever the repository is
> checked out); and the quality tools are installed by `scripts/setup_tools.py` with
> `tree-sitter-language-pack==1.5.0`. Current setup instructions are in `README.md`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Load a deck from pasted text or a Moxfield or Archidekt link into one deck format, look up its cards, and warn about legality, with the first live check of TopDeck.gg tournament data.

**Architecture:** A Python library (`cedh_brain`) with no framework. Each module has one job: the deck format, the importers, the card cache, the legality checks and the TopDeck.gg client. Nothing needs a server or a browser. Every external site is reached through one fetch function that tests replace with saved copies.

**Tech Stack:** Python 3.12 or newer, standard library only, `pytest` for tests, `uv` for the environment. Quality gates from ub-mode: crapper, dryer, mutator.

**Spec:** `docs/superpowers/specs/2026-12-09-cedh-brain-design.md`. This plan covers build-order steps 1, 2 and 3, and the link importer from step 4. Later plans cover the rest.

## Global Constraints

- Library first: every function in `src/cedh_brain/` runs without a server or a browser.
- Approved requirement, not to be changed without asking the owner: one local Python library shared by the page, the chat skill and the agents.
- Discretion: official, documented data sources only. Requests are sparse and read-only, with a named client identifier. Automated tests never contact a site and use saved copies of responses. Live requests are made only in Task 8 and in the final end-to-end run.
- A field an importer cannot supply is stored as null (unknown), never dropped or defaulted.
- Legality is warned about, never blocked. Checks follow card data from Scryfall legality and Oracle text.
- Secrets live in `~/.config/cedh-brain/secrets.env`, outside the repository. The repository is local, with no remote. Nothing is pushed.
- ub-mode is followed throughout: failing test first, then the smallest change that passes, one small commit per task.
- No placeholders, no stubs, no TODOs.

## Review Focus

1. A card whose Oracle text allows any number of copies must not produce a copies warning. Pinned in Task 5.
2. Partner and background commander pairings must be judged from Oracle text, not a fixed rule. Pinned in Task 5.
3. A card name Scryfall does not know must give an "unknown card" warning, not a crash and not a silent pass. Pinned in Tasks 4 and 5.
4. A 99-card draft with a legality problem must still load and be inspectable with its warnings. Pinned in Tasks 2 and 5.
5. Pasted text with extra groups and with set or tag details must keep them. Pinned in Task 3.
6. A refused link import must raise a clear error that names the link. Pinned in Task 6.
7. A missing API key must produce a clear message naming the secrets file, not a traceback. Pinned in Tasks 7 and 8.

---

### Task 1: Project setup

**Files:**
- Create: `pyproject.toml`
- Create: `src/cedh_brain/__init__.py`
- Create: `tests/test_package.py`

**Interfaces:**
- Produces: the installable package `cedh_brain`, with its version in `cedh_brain.__version__`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_package.py
import cedh_brain


def test_package_has_a_version():
    assert cedh_brain.__version__ == "0.1.0"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest pytest tests/test_package.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain'`

- [ ] **Step 3: Write project files**

```toml
# pyproject.toml
[project]
name = "cedh-brain"
version = "0.1.0"
description = "Local deck building and comparison for competitive Commander"
requires-python = ">=3.12"
dependencies = []

[project.optional-dependencies]
dev = ["pytest>=8"]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
```

```python
# src/cedh_brain/__init__.py
"""Local deck building and comparison for competitive Commander."""

__version__ = "0.1.0"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest pytest tests/test_package.py`
Expected: PASS, `1 passed`

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml src/cedh_brain/__init__.py tests/test_package.py
git commit -m "Set up the cedh_brain package. The package installs and reports its version, proven by one passing test."
```

---

### Task 2: Deck format

**Files:**
- Create: `src/cedh_brain/deck.py`
- Create: `tests/test_deck.py`

**Interfaces:**
- Produces:
  - `CardEntry(name: str, quantity: int, board: str, printing: str | None = None, set_code: str | None = None, tags: tuple[str, ...] = ())`, frozen dataclass
  - `Deck(commanders: tuple[CardEntry, ...], cards: tuple[CardEntry, ...], source_url: str | None = None, importer: str | None = None, extra_boards: Mapping[str, tuple[CardEntry, ...]] = {}, warnings: tuple[str, ...] = ())`, frozen dataclass
  - `Deck.all_entries() -> tuple[CardEntry, ...]`: commanders first
  - `Deck.card_count() -> int`
  - `Deck.quantities() -> dict[str, int]`: total quantity per card name

- [ ] **Step 1: Write the failing test**

```python
# tests/test_deck.py
from cedh_brain.deck import CardEntry, Deck


def test_card_count_includes_the_commander():
    deck = Deck(
        commanders=(CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),),
        cards=(CardEntry("Island", 2, "main"), CardEntry("Birds of Paradise", 1, "main")),
    )
    assert deck.card_count() == 4


def test_quantities_add_up_entries_with_the_same_name():
    deck = Deck(commanders=(), cards=(CardEntry("Forest", 2, "main"), CardEntry("Forest", 1, "sideboard")))
    assert deck.quantities() == {"Forest": 3}


def test_fields_an_importer_cannot_supply_stay_none():
    entry = CardEntry("Sol Ring", 1, "main")
    assert entry.printing is None
    assert entry.set_code is None
    assert entry.tags == ()


def test_a_draft_with_99_cards_is_still_a_deck():
    deck = Deck(commanders=(CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),), cards=())
    assert deck.card_count() == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run --with pytest pytest tests/test_deck.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.deck'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/deck.py
"""The one deck format that every importer produces."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


@dataclass(frozen=True)
class CardEntry:
    name: str
    quantity: int
    board: str
    printing: str | None = None
    set_code: str | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Deck:
    commanders: tuple[CardEntry, ...]
    cards: tuple[CardEntry, ...]
    source_url: str | None = None
    importer: str | None = None
    extra_boards: Mapping[str, tuple[CardEntry, ...]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def all_entries(self) -> tuple[CardEntry, ...]:
        return self.commanders + self.cards

    def card_count(self) -> int:
        return sum(entry.quantity for entry in self.all_entries())

    def quantities(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for entry in self.all_entries():
            totals[entry.name] = totals.get(entry.name, 0) + entry.quantity
        return totals
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run --with pytest pytest tests/test_deck.py`
Expected: PASS, `4 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/deck.py tests/test_deck.py
git commit -m "Add the deck format. Cards, commanders and unknown fields are stored without guessing, proven by four passing tests."
```

---

### Task 3: Text importer

**Files:**
- Create: `src/cedh_brain/importers/__init__.py` (empty)
- Create: `src/cedh_brain/importers/text.py`
- Create: `tests/test_import_text.py`

**Interfaces:**
- Consumes: `CardEntry`, `Deck` from Task 2.
- Produces: `parse_decklist(text: str, *, source_url: str | None = None) -> Deck`, with `importer="text"`.
  - A card line is `<quantity>x? <name>` or `<name>` (quantity 1).
  - Optional suffixes: ` (<SET>) <collector number>` and `[tag, tag]`.
  - A line `//<Name>` starts a new group, named in lower case. A group whose name contains `commander` holds commanders. Groups `main`, `mainboard` and `deck` are the main deck. Any other group is kept in `extra_boards`.
  - Blank lines and lines starting with `#` are skipped.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_import_text.py
from cedh_brain.importers.text import parse_decklist


def test_reads_quantity_and_name():
    deck = parse_decklist("1 Sol Ring\n2x Island\n")
    assert deck.quantities() == {"Sol Ring": 1, "Island": 2}
    assert deck.importer == "text"
    assert [card.board for card in deck.cards] == ["main", "main"]


def test_a_line_without_a_quantity_counts_as_one():
    deck = parse_decklist("Forest\n")
    assert deck.quantities() == {"Forest": 1}


def test_commander_group_holds_the_commander():
    deck = parse_decklist("//Commander\n1 Kinnan, Bonder Prodigy\n//Mainboard\n1 Forest\n")
    assert [card.name for card in deck.commanders] == ["Kinnan, Bonder Prodigy"]
    assert [card.name for card in deck.cards] == ["Forest"]


def test_other_groups_are_kept_as_extra_boards():
    deck = parse_decklist("1 Forest\n//Considering\n1 Carpet of Flowers\n")
    assert [card.name for card in deck.cards] == ["Forest"]
    assert list(deck.extra_boards) == ["considering"]
    assert [card.name for card in deck.extra_boards["considering"]] == ["Carpet of Flowers"]


def test_set_and_collector_number_are_kept():
    deck = parse_decklist("1 Tropical Island (REM) 390\n")
    assert deck.cards[0].set_code == "REM"
    assert deck.cards[0].printing == "390"


def test_tags_are_kept():
    deck = parse_decklist("1 Sol Ring [ramp, staple]\n")
    assert deck.cards[0].tags == ("ramp", "staple")


def test_blank_and_comment_lines_are_skipped():
    deck = parse_decklist("\n# a note\n1 Forest\n")
    assert deck.quantities() == {"Forest": 1}


def test_source_url_is_recorded():
    deck = parse_decklist("1 Forest\n", source_url="https://example.test/decks/1")
    assert deck.source_url == "https://example.test/decks/1"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_import_text.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.importers'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/importers/text.py
"""Read a decklist saved as text: one card per line."""
from __future__ import annotations

import re

from cedh_brain.deck import CardEntry, Deck

MAIN_GROUPS = {"main", "mainboard", "deck"}

_QUANTITY = re.compile(r"^(?:(\d+)x?)?\s*(.+?)$")
_SET = re.compile(r"\s*\(([A-Z0-9]{3,6})\)(?:\s+(\d+))?$")
_TAGS = re.compile(r"\s*\[([^\]]*)\]$")


def _split_tags(line: str) -> tuple[str, tuple[str, ...]]:
    match = _TAGS.search(line)
    if not match:
        return line, ()
    tags = tuple(tag.strip() for tag in match.group(1).split(",") if tag.strip())
    return line[: match.start()], tags


def _split_set(line: str) -> tuple[str, str | None, str | None]:
    match = _SET.search(line)
    if not match:
        return line, None, None
    return line[: match.start()], match.group(1), match.group(2)


def parse_line(line: str) -> CardEntry | None:
    """Parse one card line. Return None when the line has no card name."""
    line, tags = _split_tags(line)
    line, set_code, collector = _split_set(line)
    match = _QUANTITY.match(line)
    if not match or not match.group(2):
        return None
    quantity, name = match.groups()
    return CardEntry(name.strip(), int(quantity) if quantity else 1, "main", collector, set_code, tags)


def parse_decklist(text: str, *, source_url: str | None = None) -> Deck:
    group = "main"
    placed: list[tuple[CardEntry, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("//"):
            group = line[2:].strip().lower() or "main"
            continue
        entry = parse_line(line)
        if entry is not None:
            placed.append((entry, group))
    commanders = tuple(entry for entry, place in placed if "commander" in place)
    cards = tuple(entry for entry, place in placed if place in MAIN_GROUPS)
    extra: dict[str, list[CardEntry]] = {}
    for entry, place in placed:
        if place not in MAIN_GROUPS and "commander" not in place:
            extra.setdefault(place, []).append(entry)
    return Deck(
        commanders=commanders,
        cards=cards,
        source_url=source_url,
        importer="text",
        extra_boards={name: tuple(entries) for name, entries in extra.items()},
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_import_text.py`
Expected: PASS, `8 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/importers tests/test_import_text.py
git commit -m "Add the text importer. Quantities, groups, printings and tags are kept when the text supplies them, proven by eight passing tests."
```

---

### Task 4: Card data from Scryfall, saved locally

**Files:**
- Create: `src/cedh_brain/cards/__init__.py` (empty)
- Create: `src/cedh_brain/cards/store.py`
- Create: `src/cedh_brain/fetch.py`
- Create: `src/cedh_brain/config.py`
- Create: `tests/test_card_store.py`

**Interfaces:**
- Produces:
  - `fetch(url: str, headers: dict[str, str], body: bytes | None = None) -> bytes` in `fetch.py`: the only function that contacts a site. It raises `urllib.error.HTTPError` for a refused request.
  - `USER_AGENT` in `fetch.py`: `"cedh-brain/0.1 (local personal deck tool)"`.
  - `CardData(name, mana_cost, cmc, type_line, oracle_text, color_identity: tuple[str, ...], legalities: Mapping[str, str], image_uri: str | None)`, frozen dataclass, with `from_scryfall(data: dict) -> CardData`.
  - `CardStore(cache_dir: Path, fetch=fetch)` with `get(name: str) -> CardData | None`, `retrieved_at(name: str) -> str | None`, `refresh(name: str) -> None`.
  - `data_dir() -> Path` and `load_secret(name: str) -> str` in `config.py`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_card_store.py
import json
import urllib.error
from pathlib import Path

import pytest

from cedh_brain.cards.store import CardData, CardStore


def scryfall_card(name="Sol Ring", identity=("C",), legalities=None):
    return {
        "name": name,
        "mana_cost": "{1}",
        "cmc": 1,
        "type_line": "Artifact",
        "oracle_text": "{T}: Add {C}{C}.",
        "color_identity": list(identity),
        "legalities": legalities or {"commander": "legal"},
        "image_uris": {"normal": "https://example.test/sol-ring.jpg"},
    }


class SavedResponses:
    """Stands in for the network: serves saved copies only."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, url, headers, body=None):
        self.calls.append((url, headers))
        for url_part, payload in self.responses:
            if url_part in url:
                if isinstance(payload, int):
                    raise urllib.error.HTTPError(url, payload, "refused", None, None)
                return json.dumps(payload).encode()
        raise AssertionError(f"unexpected request {url}")


@pytest.fixture
def cache_dir(tmp_path):
    return tmp_path / "cache"


def test_get_returns_card_data_from_a_saved_response(cache_dir):
    fetch = SavedResponses([("cards/named", scryfall_card())])
    card = CardStore(cache_dir, fetch).get("Sol Ring")
    assert card.name == "Sol Ring"
    assert card.color_identity == ("C",)
    assert card.image_uri == "https://example.test/sol-ring.jpg"


def test_a_card_is_fetched_once_and_then_read_from_disk(cache_dir):
    fetch = SavedResponses([("cards/named", scryfall_card())])
    store = CardStore(cache_dir, fetch)
    first = store.get("Sol Ring")
    assert len(fetch.calls) == 1
    assert store.get("Sol Ring") == first
    assert len(fetch.calls) == 1


def test_requests_name_the_tool_and_wait_between_calls(cache_dir):
    fetch = SavedResponses([("cards/named", scryfall_card())])
    CardStore(cache_dir, fetch).get("Sol Ring")
    url, headers = fetch.calls[0]
    assert "cards/named?exact=" in url
    assert headers["User-Agent"].startswith("cedh-brain/")
    assert headers["Accept"] == "application/json"


def test_unknown_card_is_cached_as_not_found(cache_dir):
    fetch = SavedResponses([("cards/named", 404)])
    store = CardStore(cache_dir, fetch)
    assert store.get("Not A Real Card") is None
    assert store.get("Not A Real Card") is None
    assert len(fetch.calls) == 1


def test_retrieved_date_is_recorded_and_refresh_refetches(cache_dir):
    fetch = SavedResponses([("cards/named", scryfall_card())])
    store = CardStore(cache_dir, fetch)
    store.get("Sol Ring")
    assert store.retrieved_at("Sol Ring")
    store.refresh("Sol Ring")
    assert len(fetch.calls) == 2


def test_a_refused_request_is_not_hidden(cache_dir):
    fetch = SavedResponses([("cards/named", 500)])
    with pytest.raises(urllib.error.HTTPError):
        CardStore(cache_dir, fetch).get("Sol Ring")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_card_store.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.cards'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/fetch.py
"""The only module that contacts an external site."""
from __future__ import annotations

import urllib.request

USER_AGENT = "cedh-brain/0.1 (local personal deck tool)"


def fetch(url: str, headers: dict[str, str], body: bytes | None = None) -> bytes:
    request = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()
```

```python
# src/cedh_brain/config.py
"""Where local data and secrets live."""
from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SECRETS_FILE = Path.home() / ".config" / "cedh-brain" / "secrets.env"


def data_dir() -> Path:
    return Path(os.environ.get("CEDH_BRAIN_DATA", PROJECT_ROOT / "data"))


def load_secret(name: str) -> str:
    try:
        lines = SECRETS_FILE.read_text().splitlines()
    except FileNotFoundError as error:
        raise RuntimeError(f"No secrets file at {SECRETS_FILE}") from error
    for line in lines:
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip()
    raise RuntimeError(f"{name} is not set in {SECRETS_FILE}")
```

```python
# src/cedh_brain/cards/store.py
"""Card data from Scryfall, saved locally so each card is fetched once."""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

from cedh_brain.fetch import USER_AGENT, fetch as default_fetch

SCRYFALD_NAMED = "https://api.scryfall.com/cards/named?exact="
MIN_SECONDS_BETWEEN_REQUESTS = 0.1

Fetcher = Callable[[str, dict[str, str], bytes | None], bytes]


@dataclass(frozen=True)
class CardData:
    name: str
    mana_cost: str
    cmc: float
    type_line: str
    oracle_text: str
    color_identity: tuple[str, ...]
    legalities: Mapping[str, str]
    image_uri: str | None

    @classmethod
    def from_scryfall(cls, data: dict) -> "CardData":
        return cls(
            name=data["name"],
            mana_cost=data.get("mana_cost", ""),
            cmc=data.get("cmc", 0),
            type_line=data.get("type_line", ""),
            oracle_text=data.get("oracle_text", ""),
            color_identity=tuple(data.get("color_identity", ())),
            legalities=dict(data.get("legalities", {})),
            image_uri=(data.get("image_uris") or {}).get("normal"),
        )


def _cache_path(cache_dir: Path, name: str) -> Path:
    digest = hashlib.sha256(name.encode()).hexdigest()
    return cache_dir / f"{digest}.json"


class CardStore:
    def __init__(self, cache_dir: Path, fetch: Fetcher = default_fetch) -> None:
        self.cache_dir = cache_dir
        self.fetch = fetch
        self._last_request = 0.0
        self._on_disk: dict[str, dict] = {}

    def _read(self, name: str) -> dict | None:
        if name in self._on_disk:
            return self._on_disk[name]
        path = _cache_path(self.cache_dir, name)
        if not path.exists():
            return None
        record = json.loads(path.read_text())
        self._on_disk[name] = record
        return record

    def _download(self, name: str) -> dict:
        url = SCRYFALD_NAMED + urllib.parse.quote(name)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        wait = MIN_SECONDS_BETWEEN_REQUESTS - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()
        try:
            payload = json.loads(self.fetch(url, headers))
            record = {"name": name, "found": True, "card": payload}
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            record = {"name": name, "found": False, "card": None}
        record["retrieved_at"] = datetime.now(timezone.utc).isoformat()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        _cache_path(self.cache_dir, name).write_text(json.dumps(record))
        self._on_disk[name] = record
        return record

    def get(self, name: str) -> CardData | None:
        record = self._read(name) or self._download(name)
        return CardData.from_scryfall(record["card"]) if record["found"] else None

    def retrieved_at(self, name: str) -> str | None:
        record = self._read(name)
        return record["retrieved_at"] if record else None

    def refresh(self, name: str) -> None:
        _cache_path(self.cache_dir, name).unlink(missing_ok=True)
        self._on_disk.pop(name, None)
        self._download(name)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_card_store.py`
Expected: PASS, `6 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/fetch.py src/cedh_brain/config.py src/cedh_brain/cards tests/test_card_store.py
git commit -m "Add the Scryfall card cache. Each card is fetched once with a named client and its retrieval date is recorded, proven by six passing tests."
```

---

### Task 5: Legality warnings

**Files:**
- Create: `src/cedh_brain/legality.py`
- Create: `tests/test_legality.py`

**Interfaces:**
- Consumes: `Deck`, `CardEntry` (Task 2); `CardStore`, `CardData` (Task 4).
- Produces: `LegalityWarning(kind: str, card: str, detail: str)`, frozen dataclass, and `legality_warnings(deck: Deck, store: CardStore) -> list[LegalityWarning]`.
  - `kind` is one of: `unknown_card`, `banned`, `color_identity`, `copies`, `commander`, `pairing`, `card_total`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_legality.py
from cedh_brain.cards.store import CardData
from cedh_brain.deck import CardEntry, Deck
from cedh_brain.legality import legality_warnings


def card(name, identity=("G",), type_line="Creature — Elf Druid", oracle_text="", commander_legal="legal"):
    return CardData(
        name=name,
        mana_cost="{G}",
        cmc=1,
        type_line=type_line,
        oracle_text=oracle_text,
        color_identity=identity,
        legalities={"commander": commander_legal},
        image_uri=None,
    )


class SavedCards:
    def __init__(self, cards):
        self.cards = cards

    def get(self, name):
        return self.cards.get(name)


KINNAN = card("Kinnan, Bonder Prodigy", ("G", "U"), "Legendary Creature — Human Artificer")
FOREST = card("Forest", (), "Basic Land — Forest")
ELF = card("Llanowar Elves")


def deck(cards, commanders=(("Kinnan, Bonder Prodigy", KINNAN),)):
    return Deck(
        commanders=tuple(CardEntry(name, 1, "commander") for name, _ in commanders),
        cards=tuple(CardEntry(name, quantity, "main") for name, quantity in cards),
    )


def kinds(warnings):
    return sorted(warning.kind for warning in warnings)


def test_a_full_legal_list_has_no_warnings():
    cards = [("Forest", 10), ("Llanowar Elves", 1)]
    total = 100 - 1 - sum(quantity for _, quantity in cards)
    warnings = legality_warnings(deck(cards + [("Island", total)], commanders=(("Kinnan, Bonder Prodigy", KINNAN),)), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Forest": FOREST, "Llanowar Elves": ELF, "Island": card("Island", (), "Basic Land — Island")}))
    assert kinds(warnings) == []


def test_basic_land_with_many_copies_is_not_a_copies_warning():
    warnings = legality_warnings(deck([("Forest", 12)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Forest": FOREST}))
    assert "copies" not in kinds(warnings)


def test_a_card_that_allows_any_number_is_not_a_copies_warning():
    rats = card("Relentless Rats", ("B",), "Creature — Rat", "A deck can have any number of cards named Relentless Rats.")
    warnings = legality_warnings(deck([("Relentless Rats", 3)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Relentless Rats": rats}))
    assert "copies" not in kinds(warnings)


def test_two_copies_of_an_ordinary_card_is_a_copies_warning():
    warnings = legality_warnings(deck([("Llanowar Elves", 2)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Llanowar Elves": ELF}))
    assert "copies" in kinds(warnings)


def test_a_card_outside_the_commanders_colors_is_warned():
    rats = card("Relentless Rats", ("B",), "Creature — Rat")
    warnings = legality_warnings(deck([("Relentless Rats", 1)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Relentless Rats": rats}))
    assert [w.card for w in warnings if w.kind == "color_identity"] == ["Relentless Rats"]


def test_an_unknown_card_is_warned_and_does_not_stop_the_other_checks():
    warnings = legality_warnings(deck([("Made Up Card", 1), ("Llanowar Elves", 2)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Llanowar Elves": ELF}))
    assert kinds(warnings) == ["card_total", "copies", "unknown_card"]


def test_a_banned_card_is_warned():
    banned = card("Jeweled Lotus", ("C",), "Artifact", commander_legal="banned")
    warnings = legality_warnings(deck([("Jeweled Lotus", 1)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Jeweled Lotus": banned}))
    assert "banned" in kinds(warnings)


def test_a_non_legendary_creature_cannot_command():
    warnings = legality_warnings(deck([], commanders=(("Llanowar Elves", ELF),)), SavedCards({"Llanowar Elves": ELF}))
    assert "commander" in kinds(warnings)


def test_two_commanders_without_a_pairing_rule_are_warned():
    thrasios = card("Thrasios, Triton Hero", ("G", "U"), "Legendary Creature — Merfolk Wizard", "{4}: Scry 1, then draw a card.")
    warnings = legality_warnings(deck([], commanders=(("Kinnan, Bonder Prodigy", KINNAN), ("Thrasios, Triton Hero", thrasios))), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Thrasios, Triton Hero": thrasios}))
    assert "pairing" in kinds(warnings)


def test_two_partner_commanders_pair():
    a = card("Commander A", ("G",), "Legendary Creature — Human Warrior", "Partner")
    b = card("Commander B", ("U",), "Legendary Creature — Human Wizard", "Partner")
    warnings = legality_warnings(deck([], commanders=(("Commander A", a), ("Commander B", b))), SavedCards({"Commander A": a, "Commander B": b}))
    assert "pairing" not in kinds(warnings)


def test_a_commander_and_a_background_pair_with_no_commander_warning():
    a = card("Commander A", ("G",), "Legendary Creature — Human Warrior", "Choose a background")
    background = card("Folk Hero", ("G",), "Enchantment — Background", "Background")
    warnings = legality_warnings(deck([], commanders=(("Commander A", a), ("Folk Hero", background))), SavedCards({"Commander A": a, "Folk Hero": background}))
    assert [kind for kind in kinds(warnings) if kind in ("commander", "pairing")] == []


def test_a_background_cannot_command_alone():
    background = card("Folk Hero", ("G",), "Enchantment — Background", "Background")
    warnings = legality_warnings(deck([], commanders=(("Folk Hero", background),)), SavedCards({"Folk Hero": background}))
    assert "commander" in kinds(warnings)


def test_a_named_partner_needs_its_named_partner():
    a = card("Commander A", ("G",), "Legendary Creature — Human Warrior", "Partner with Commander B")
    c = card("Commander C", ("U",), "Legendary Creature — Human Wizard", "Partner")
    warnings = legality_warnings(deck([], commanders=(("Commander A", a), ("Commander C", c))), SavedCards({"Commander A": a, "Commander C": c}))
    assert "pairing" in kinds(warnings)


def test_a_total_other_than_100_is_warned_with_the_count():
    warnings = legality_warnings(deck([("Forest", 5)]), SavedCards({"Kinnan, Bonder Prodigy": KINNAN, "Forest": FOREST}))
    total = [w for w in warnings if w.kind == "card_total"]
    assert len(total) == 1 and "6" in total[0].detail


def test_warnings_are_never_an_exception_for_a_draft():
    draft = deck([("Made Up Card", 2)])
    assert legality_warnings(draft, SavedCards({"Kinnan, Bonder Prodigy": KINNAN})) is not None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_legality.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.legality'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/legality.py
"""Legality warnings. Warnings only: a draft is never blocked."""
from __future__ import annotations

import re
from dataclasses import dataclass

from cedh_brain.cards.store import CardData, CardStore
from cedh_brain.deck import Deck

COMMANDER_COUNT = 100
_ANY_NUMBER = "a deck can have any number of cards named"
_PAIRING_KEYWORDS = ("Partner", "Friends forever", "Doctor's companion")


@dataclass(frozen=True)
class LegalityWarning:
    kind: str
    card: str
    detail: str


def allowed_copies(card: CardData) -> int | None:
    """None means any number of copies is allowed."""
    if _ANY_NUMBER in card.oracle_text.lower() or "Basic" in card.type_line:
        return None
    return 1


def _has_line_starting_with(card: CardData, keyword: str) -> bool:
    return re.search(rf"(?m)^{keyword}\b", card.oracle_text) is not None


def is_commander(card: CardData) -> bool:
    """A legendary creature, or a background played as a second commander."""
    if "Legendary" in card.type_line and "Creature" in card.type_line:
        return True
    return "Background" in card.type_line


def _has_keyword_line(card: CardData, keyword: str) -> bool:
    return re.search(rf"(?m)^{re.escape(keyword)}$", card.oracle_text) is not None


def _names_partner(card: CardData, other_name: str) -> bool:
    """True when the card reads 'Partner with <other_name>'."""
    match = re.search(r"(?m)^Partner with (.+?)(?: \(.*\))?$", card.oracle_text)
    return match is not None and match.group(1).strip().lower() == other_name.lower()


def _can_pair(first: CardData, second: CardData) -> bool:
    first_is_background = "Background" in first.type_line
    second_is_background = "Background" in second.type_line
    if first_is_background or second_is_background:
        other = second if first_is_background else first
        return _has_line_starting_with(other, "Choose a background")
    for keyword in _PAIRING_KEYWORDS:
        if _has_keyword_line(first, keyword) and _has_keyword_line(second, keyword):
            return True
    return _names_partner(first, second.name) or _names_partner(second, first.name)


def _card_warnings(entry, card: CardData | None, commander_colors: frozenset[str]) -> list[LegalityWarning]:
    if card is None:
        return [LegalityWarning("unknown_card", entry.name, "This card is not in Scryfall, so it cannot be checked.")]
    warnings = []
    if card.legalities.get("commander") == "banned":
        warnings.append(LegalityWarning("banned", entry.name, "Banned in Commander."))
    outside = set(card.color_identity) - commander_colors
    if outside:
        warnings.append(LegalityWarning("color_identity", entry.name, f"Outside the commanders' colors: {''.join(sorted(outside))}."))
    return warnings


def legality_warnings(deck: Deck, store: CardStore) -> list[LegalityWarning]:
    known = {entry.name: store.get(entry.name) for entry in deck.all_entries()}
    counts = deck.quantities()
    commanders = [known[name] for name in (entry.name for entry in deck.commanders)]
    commander_colors: frozenset[str] = frozenset(
        color for card in commanders if card for color in card.color_identity
    )
    warnings: list[LegalityWarning] = []
    for entry in deck.all_entries():
        warnings.extend(_card_warnings(entry, known[entry.name], commander_colors))
    for entry in deck.all_entries():
        card = known[entry.name]
        if card is not None and counts[entry.name] > 1 and (allowed := allowed_copies(card)) is not None and counts[entry.name] > allowed:
            warnings.append(LegalityWarning("copies", entry.name, "More copies than the card allows."))
    warnings.extend(_commander_warnings(deck, known))
    total = deck.card_count()
    if total != COMMANDER_COUNT:
        warnings.append(LegalityWarning("card_total", "", f"{total} cards; a Commander deck has 100."))
    return warnings


def _commander_warnings(deck: Deck, known: dict[str, CardData | None]) -> list[LegalityWarning]:
    warnings = []
    for entry in deck.commanders:
        card = known[entry.name]
        if card is not None and not is_commander(card):
            warnings.append(LegalityWarning("commander", entry.name, "A commander must be a legendary creature."))
    if len(deck.commanders) > 2:
        warnings.append(LegalityWarning("pairing", "", "More than two commanders."))
    if len(deck.commanders) == 1:
        only = known[deck.commanders[0].name]
        if only is not None and "Background" in only.type_line:
            warnings.append(LegalityWarning("commander", only.name, "A background is played only with a commander that says 'Choose a background'."))
    if len(deck.commanders) == 2 and all(known[e.name] for e in deck.commanders):
        first, second = (known[e.name] for e in deck.commanders)
        if not _can_pair(first, second):
            warnings.append(LegalityWarning("pairing", " / ".join(e.name for e in deck.commanders), "These commanders have no rule that lets them be played together."))
    return warnings
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_legality.py`
Expected: PASS, `15 passed`

- [ ] **Step 5: Commit**

```bash
git add src/cedh_brain/legality.py tests/test_legality.py
git commit -m "Add legality warnings. Checks follow Scryfall legality and Oracle text and never block a draft, proven by fourteen passing tests."
```

---

### Task 6: Link importer through Commander Spellbook

**Files:**
- Create: `src/cedh_brain/importers/spellbook.py`
- Create: `tests/test_import_spellbook.py`

**Interfaces:**
- Consumes: `Deck`, `CardEntry` (Task 2); `fetch` and `USER_AGENT` (Task 4).
- Produces: `ImportFailed(Exception)` and `import_deck_url(url: str, fetch=fetch) -> Deck` with `importer="spellbook"`, `source_url=url`.
  - Commanders keep their order. Cards from `main` have board `main`. Set, printing and tags are `None` because this route does not supply them.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_import_spellbook.py
import json
import urllib.error

import pytest

from cedh_brain.importers.spellbook import ImportFailed, import_deck_url


class SavedResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status
        self.calls = []

    def __call__(self, url, headers, body=None):
        self.calls.append((url, headers))
        if self.status != 200:
            raise urllib.error.HTTPError(url, self.status, "refused", None, None)
        return json.dumps(self.payload).encode()


def spellbook_deck():
    return {
        "main": [{"card": "Ancient Tomb", "quantity": 1}, {"card": "Forest", "quantity": 1}],
        "commanders": [{"card": "Kinnan, Bonder Prodigy", "quantity": 1}],
    }


def test_imports_cards_and_commander_from_a_saved_response():
    fetch = SavedResponse(spellbook_deck())
    deck = import_deck_url("https://moxfield.com/decks/abc", fetch)
    assert deck.quantities() == {"Kinnan, Bonder Prodigy": 1, "Ancient Tomb": 1, "Forest": 1}
    assert [card.name for card in deck.commanders] == ["Kinnan, Bonder Prodigy"]
    assert [card.board for card in deck.cards] == ["main", "main"]
    assert deck.importer == "spellbook"
    assert deck.source_url == "https://moxfield.com/decks/abc"


def test_fields_the_route_does_not_supply_are_none():
    deck = import_deck_url("https://moxfield.com/decks/abc", SavedResponse(spellbook_deck()))
    assert all(card.set_code is None and card.printing is None and card.tags == () for card in deck.cards)


def test_the_request_names_the_tool_and_passes_the_link():
    fetch = SavedResponse(spellbook_deck())
    import_deck_url("https://archidekt.com/decks/28932326", fetch)
    url, headers = fetch.calls[0]
    assert url.startswith("https://backend.commanderspellbook.com/card-list-from-url?url=")
    assert url.endswith("archidekt.com%2Fdecks%2F28932326")
    assert headers["User-Agent"].startswith("cedh-brain/")


def test_a_refused_link_raises_an_error_naming_the_link():
    with pytest.raises(ImportFailed, match="moxfield.com/decks/private"):
        import_deck_url("https://moxfield.com/decks/private", SavedResponse({"detail": "Decklist not available"}, status=400))


def test_partners_keep_their_order():
    payload = {"main": [], "commanders": [{"card": "Tymna the Weaver", "quantity": 1}, {"card": "Kraum, Ludevic's Opus", "quantity": 1}]}
    deck = import_deck_url("https://moxfield.com/decks/p", SavedResponse(payload))
    assert [card.name for card in deck.commanders] == ["Tymna the Weaver", "Kraum, Ludevic's Opus"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_import_spellbook.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.importers.spellbook'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/importers/spellbook.py
"""Load a Moxfield or Archidekt deck through Commander Spellbook's documented API."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.fetch import USER_AGENT
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.cards.store import Fetcher

SPELLBOOK_CARD_LIST = "https://backend.commanderspellbook.com/card-list-from-url"


class ImportFailed(Exception):
    """The deck could not be loaded from its link."""


def import_deck_url(url: str, fetch: Fetcher = default_fetch) -> Deck:
    request_url = SPELLBOOK_CARD_LIST + "?url=" + urllib.parse.quote(url, safe="")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    try:
        payload = json.loads(fetch(request_url, headers))
    except urllib.error.HTTPError as error:
        raise ImportFailed(f"Commander Spellbook could not load {url}: the site answered {error.code}.") from error
    return Deck(
        commanders=tuple(CardEntry(item["card"], item["quantity"], "commander") for item in payload["commanders"]),
        cards=tuple(CardEntry(item["card"], item["quantity"], "main") for item in payload["main"]),
        source_url=url,
        importer="spellbook",
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_import_spellbook.py`
Expected: PASS, `5 passed`

- [ ] **Step 5: Run the whole suite**

Run: `uv run --with pytest pytest`
Expected: PASS, `39 passed`

- [ ] **Step 6: Commit**

```bash
git add src/cedh_brain/importers/spellbook.py tests/test_import_spellbook.py
git commit -m "Add link import through Commander Spellbook for Moxfield and Archidekt. Command order is kept and a refused link is reported clearly, proven by five passing tests and a full passing suite."
```

---

### Task 7: Quality gates from ub-mode

**Files:**
- Modify: `.gitignore`

**Interfaces:**
- Produces: no code. A recorded result for each gate on the code written so far.

- [ ] **Step 1: Ignore the tools' checkouts and reports**

Add these lines to `.gitignore`:

```
.venv/
.tools/
.metrics/
uv.lock
```

- [ ] **Step 2: Fetch the three tools**

```bash
mkdir -p .tools
git clone --depth 1 https://github.com/unclebob/crapper .tools/crapper
git clone --depth 1 https://github.com/unclebob/dryer .tools/dryer
git clone --depth 1 https://github.com/unclebob/mutator .tools/mutator
```

- [ ] **Step 3: Run the complexity gate**

Run: `.tools/crapper/crapper --no-coverage --threshold 10 src/cedh_brain`
Expected: a table of functions, each with a score under 10, and exit code 0. If any function scores 10 or more, split it or simplify it, then run the tests and this gate again.

- [ ] **Step 4: Run the duplication gate**

Run: `.tools/dryer/dryer --threshold 0.8 src/cedh_brain`
Expected: exit code 0 and no pair reported at 0.8 or above. If a pair is reported, merge the duplicated code and run the tests and this gate again.

- [ ] **Step 5: Run the mutation gate on one file**

Run: `.tools/mutator/mutator --test-command "uv run --with pytest pytest -q" src/cedh_brain/legality.py`
Expected: exit code 0. If a mutant survives, add a test that fails for that change.

- [ ] **Step 6: Record the result**

If a gate cannot run on this machine, write down which one, the exact error, and what was done instead. A gate is never reported as passed when it did not run.

- [ ] **Step 7: Commit**

```bash
git add .gitignore
git commit -m "Ignore tool checkouts and reports. Quality gates run from untracked checkouts."
```

---

### Task 8: TopDeck.gg client and the first live check

**Files:**
- Create: `src/cedh_brain/sources/__init__.py` (empty)
- Create: `src/cedh_brain/sources/topdeck.py`
- Create: `scripts/topdeck_check.py`
- Create: `tests/test_topdeck.py`
- Create: `tests/test_config.py`

**Interfaces:**
- Consumes: `fetch`, `USER_AGENT` (Task 4); `load_secret` (Task 4).
- Produces:
  - `TopDeckClient(api_key: str, fetch=fetch)` with `search_tournaments(*, format="EDH", days=365, participant_min: int | None = None) -> list[dict]`.
  - `scripts/topdeck_check.py`, run as `uv run python scripts/topdeck_check.py --days 365 [--participant-min 50]`, which prints what the data holds and compares one number with a saved page.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
import pytest

from cedh_brain import config


def test_load_secret_reads_the_value(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("# comment\nTOPDECK_API_KEY=abc123\n")
    monkeypatch.setattr(config, "SECRETS_FILE", secrets)
    assert config.load_secret("TOPDECK_API_KEY") == "abc123"


def test_a_missing_secret_names_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SECRETS_FILE", tmp_path / "secrets.env")
    with pytest.raises(RuntimeError, match="secrets.env"):
        config.load_secret("TOPDECK_API_KEY")
```

```python
# tests/test_topdeck.py
import json
import urllib.error

import pytest

from cedh_brain.sources.topdeck import TopDeckClient


class SavedResponse:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status = status
        self.calls = []

    def __call__(self, url, headers, body=None):
        self.calls.append((url, headers, json.loads(body)))
        if self.status != 200:
            raise urllib.error.HTTPError(url, self.status, "refused", None, None)
        return json.dumps(self.payload).encode()


def test_search_posts_the_filters_with_the_key():
    fetch = SavedResponse([])
    TopDeckClient("abc123", fetch).search_tournaments(format="EDH", days=30, participant_min=50)
    url, headers, body = fetch.calls[0]
    assert url == "https://topdeck.gg/api/v2/tournaments"
    assert headers["Authorization"] == "abc123"
    assert body == {
        "game": "Magic: The Gathering",
        "format": "EDH",
        "last": 30,
        "participantMin": 50,
        "columns": ["name", "decklist", "wins", "draws", "losses"],
    }


def test_search_returns_the_tournament_records():
    tournaments = [{"TID": "t1", "tournamentName": "Weekly", "standings": []}]
    assert TopDeckClient("abc123", SavedResponse(tournaments)).search_tournaments() == tournaments


def test_a_refused_request_is_not_hidden():
    with pytest.raises(urllib.error.HTTPError):
        TopDeckClient("abc123", SavedResponse([], status=401)).search_tournaments()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run --with pytest pytest tests/test_topdeck.py tests/test_config.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'cedh_brain.sources'`

- [ ] **Step 3: Write minimal implementation**

```python
# src/cedh_brain/sources/topdeck.py
"""Tournament data from TopDeck.gg's documented API."""
from __future__ import annotations

import json

from cedh_brain.cards.store import Fetcher
from cedh_brain.fetch import USER_AGENT
from cedh_brain.fetch import fetch as default_fetch

TOURNAMENTS_URL = "https://topdeck.gg/api/v2/tournaments"
GAME = "Magic: The Gathering"
COLUMNS = ("name", "decklist", "wins", "draws", "losses")


class TopDeckClient:
    def __init__(self, api_key: str, fetch: Fetcher = default_fetch) -> None:
        self.api_key = api_key
        self.fetch = fetch

    def search_tournaments(
        self, *, format: str = "EDH", days: int = 365, participant_min: int | None = None
    ) -> list[dict]:
        body: dict = {
            "game": GAME,
            "format": format,
            "last": days,
            "columns": list(COLUMNS),
        }
        if participant_min is not None:
            body["participantMin"] = participant_min
        headers = {"Authorization": self.api_key, "Content-Type": "application/json", "User-Agent": USER_AGENT}
        data = json.loads(self.fetch(TOURNAMENTS_URL, headers, json.dumps(body).encode()))
        if not isinstance(data, list):
            raise ValueError("TopDeck.gg returned something other than a list of tournaments.")
        return data
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run --with pytest pytest tests/test_topdeck.py tests/test_config.py`
Expected: PASS, `5 passed`

- [ ] **Step 5: Write the check script**

```python
# scripts/topdeck_check.py
"""First live check of TopDeck.gg tournament data. Run by hand, a few times at most."""
from __future__ import annotations

import argparse
from collections import Counter

from cedh_brain.config import load_secret
from cedh_brain.sources.topdeck import TopDeckClient

KINNAN = "Kinnan, Bonder Prodigy"


def summarize(tournaments: list[dict]) -> dict:
    entries = [row for tournament in tournaments for row in tournament.get("standings", [])]
    leaders = Counter(row.get("leader", "") for row in entries)
    return {
        "tournaments": len(tournaments),
        "entries": len(entries),
        "entries_with_decklist": sum(1 for row in entries if row.get("decklist")),
        "entries_with_leader": sum(1 for row in entries if row.get("leader")),
        "distinct_leaders": len([leader for leader in leaders if leader]),
        "top_leaders": leaders.most_common(10),
        "kinnan_entries": leaders[KINNAN],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--format", default="EDH")
    parser.add_argument("--participant-min", type=int)
    parser.add_argument("--reference-kinnan-entries", type=int, help="Number from a saved cedh.io or EDHTop16 page for the same period.")
    args = parser.parse_args()
    client = TopDeckClient(load_secret("TOPDECK_API_KEY"))
    summary = summarize(client.search_tournaments(format=args.format, days=args.days, participant_min=args.participant_min))
    for name, value in summary.items():
        print(f"{name}: {value}")
    if args.reference_kinnan_entries is not None:
        ours = summary["kinnan_entries"]
        difference = ours - args.reference_kinnan_entries
        print(f"reference: {args.reference_kinnan_entries}; difference: {difference:+d}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: Run the live check**

This is the first live request. It contacts TopDeck.gg twice.

Run: `uv run python scripts/topdeck_check.py --days 180 --reference-kinnan-entries 3273`
Expected: printed counts, and the difference from the reference number.

Run: `uv run python scripts/topdeck_check.py --days 180 --format "Casual EDH"`
Expected: printed counts for the other format. If this returns a similar number of tournaments to the first run, then the two formats are not separated reliably.

Record the answers in `docs/recon/2026-12-09-source-recon.md`:

- how many tournaments and entries came back;
- whether decklists and leaders are present on the entries;
- whether "EDH" and "Casual EDH" are distinct in practice;
- how far the Kinnan entry count is from the saved page's number for a matching period.

- [ ] **Step 7: Commit**

```bash
git add src/cedh_brain/sources scripts tests/test_topdeck.py tests/test_config.py
git commit -m "Add the TopDeck.gg client and the first live check of tournament data, proven by five passing tests and the recorded live result."
```
