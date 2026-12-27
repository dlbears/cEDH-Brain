"""The workspace service: saved decks, versions, suggestions and cached analyses behind the API endpoints.

The HTTP layer stays thin (``api.py``, ``server.py``); every rule about versions, suggestions and analysis
caching lives here, so the library's own stores are the only writers on disk. Card and Commander Spellbook
traffic is serialised through one lock, so concurrent requests never exceed the sites' rate limits.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from cedh_brain import config
from cedh_brain.cards.store import CardDataError, CardStore
from cedh_brain.commanders import commander_label, commander_names
from cedh_brain.deck import Deck
from cedh_brain.edit import EditResult, search_candidates, suggest_names
from cedh_brain.fetch import fetch as default_fetch
from cedh_brain.field.field import build_field
from cedh_brain.field.presentation import CARD_CREDIT, COMBO_CREDIT
from cedh_brain.field.ratings import card_stats
from cedh_brain.importers.load import load_deck
from cedh_brain.importers.spellbook import ImportFailed
from cedh_brain.legality import legality_warnings
from cedh_brain.snapshot import Snapshot
from cedh_brain.store.codec import deck_to_dict
from cedh_brain.store.decks import DeckStore, DeckVersion, StaleBaseVersion, UnknownDeck
from cedh_brain.store.suggestions import SuggestionStore
from cedh_brain.workspace import analyses
from cedh_brain.workspace.errors import bad_input, unloadable, not_found
from cedh_brain.workspace.preview import apply_edit_operation, deck_from_body, describe_edit
from cedh_brain.workspace.refs import DEFAULT_WINDOW_DAYS, DeckRef, Filters, Previews, require_text, require_whole

COMBO_CACHE_DIR = "combos"
NOTE_MEANING = "text: a one-line change note"
CACHE_LIMIT = 64


class ResultCache:
    """In-memory analysis results; one computation per key even when requests for it arrive together.

    The first caller of a key computes while later callers wait on that key's lock and then read the stored
    result. Oldest results are evicted past the limit; a failed computation stores nothing.
    """

    def __init__(self, limit: int = CACHE_LIMIT):
        self._results: OrderedDict[Any, Any] = OrderedDict()
        self._locks: dict[Any, threading.Lock] = {}
        self._guard = threading.Lock()
        self._limit = limit

    def get_or_compute(self, key: Any, compute: Callable[[], Any]) -> Any:
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            with self._guard:
                if key in self._results:
                    self._results.move_to_end(key)
                    return self._results[key]
            result = compute()
            with self._guard:
                self._results[key] = result
                while len(self._results) > self._limit:
                    self._results.popitem(last=False)
                self._locks.pop(key, None)
            return result

    def clear(self) -> None:
        with self._guard:
            self._results.clear()


class SerialStore:
    """A card store whose calls run one at a time, so its request pacing holds across request threads."""

    def __init__(self, store: CardStore):
        self._store = store
        self._lock = threading.RLock()

    def get_many(self, names):
        with self._lock:
            return self._store.get_many(names)

    def known_names(self):
        with self._lock:
            return self._store.known_names()


def serial(fetch: Callable) -> Callable:
    """A fetch that never runs twice at once."""
    lock = threading.Lock()

    def one_at_a_time(*args, **kwargs):
        with lock:
            return fetch(*args, **kwargs)

    return one_at_a_time


class Workspace:
    """Saved decks, their suggestions and the analyses over the snapshot, with an injected fetch."""

    def __init__(
        self,
        snapshot_path: Path | None = None,
        data_dir: Path | None = None,
        *,
        fetch: Callable | None = None,
        decks: DeckStore | None = None,
        suggestions: SuggestionStore | None = None,
        default_window_days: int | None = DEFAULT_WINDOW_DAYS,
    ):
        self.default_window_days = default_window_days
        self.data_dir = Path(data_dir) if data_dir else config.data_dir()
        self.snapshot_path = Path(snapshot_path) if snapshot_path else config.snapshot_path(self.data_dir)
        self.fetch = serial(fetch if fetch is not None else default_fetch)
        self.store = SerialStore(CardStore(self.data_dir / "cards", self.fetch))
        self.decks = decks if decks is not None else DeckStore(self.data_dir / "decks")
        self.suggestions = (
            suggestions
            if suggestions is not None
            else SuggestionStore(self.data_dir / "suggestions", decks=self.decks)
        )
        self.previews = Previews()
        self.combo_cache = self.data_dir / COMBO_CACHE_DIR
        self._snapshot: Snapshot | None = None
        self._revision: str | None = None
        self._snapshot_lock = threading.Lock()
        self._cache = ResultCache()
        self._pulse = None

    def pulse(self):
        """The local Pulse read service. Opening it does not poll a feed."""
        if self._pulse is None:
            from cedh_brain.pulse.service import PulseService

            self._pulse = PulseService(self)
        return self._pulse

    # --- snapshot and cache ------------------------------------------------------------------

    def revision(self) -> str:
        return analyses.snapshot_revision(self.snapshot_path)

    def snapshot(self) -> Snapshot:
        """The snapshot, reloaded when the main file, day-file set or cut overlay changes."""
        revision = self.revision()
        with self._snapshot_lock:
            if self._snapshot is None or revision != self._revision:
                self._snapshot = Snapshot(self.snapshot_path)
                self._revision = revision
                self._cache.clear()
            return self._snapshot

    def _cached(self, kind: str, refs: tuple[DeckRef, ...], filters: Filters, inputs: Any, compute: Callable[[Snapshot], Any]) -> Any:
        """A result keyed by what it depends on: the analysis, each pinned deck version, filters, snapshot revision, inputs."""
        snapshot = self.snapshot()
        key = (kind, tuple(ref.key() for ref in refs), filters.key(), self._revision, repr(inputs))
        return self._cache.get_or_compute(key, lambda: compute(snapshot))

    # --- deck references ---------------------------------------------------------------------

    def resolve(self, ref: DeckRef) -> tuple[DeckRef, Deck, dict[str, Any]]:
        """The deck a reference names, with the reference pinned to a concrete version and where the deck came from."""
        if ref.token is not None:
            return ref, self.previews.deck(ref.token), {"kind": "preview", "token": ref.token}
        version = self._load(ref.deck_id, ref.version)
        origin = {
            "kind": "saved",
            "deck_id": ref.deck_id,
            "version": version.number,
            "name": self.decks.get(ref.deck_id).name,
            "legal": version.legal,
        }
        return ref.pinned(version.number), version.deck, origin

    # --- decks -------------------------------------------------------------------------------

    def config(self) -> dict[str, Any]:
        """What the page needs before it asks for anything else: the starting window, the snapshot's name, the credits."""
        return {
            "default_window_days": self.default_window_days,
            "snapshot": self.snapshot_path.name,
            "credits": [self.snapshot().credit, CARD_CREDIT, COMBO_CREDIT],
        }

    def list_decks(self) -> dict[str, Any]:
        return {"decks": [item.to_dict() for item in self.decks.list_decks()], "damaged": list(self.decks.damaged_entries())}

    def deck_detail(self, deck_id: str, version: int | None = None) -> dict[str, Any]:
        info = self._info(deck_id)
        loaded = self._load(deck_id, version)
        warnings = _warnings(loaded.deck, self.store)
        return {"deck": info.to_dict(), "version": {**loaded.summary(), "deck": deck_to_dict(loaded.deck)}, **warnings}

    def versions(self, deck_id: str) -> dict[str, Any]:
        info = self._info(deck_id)
        return {"deck": info.to_dict(), **self.decks.history(deck_id).to_dict()}

    def preview(self, source: Any) -> dict[str, Any]:
        """An unsaved deck read from a link or pasted text; analyses can run on it, and nothing is stored."""
        deck = _read_source(source, self.fetch)
        return {
            "token": self.previews.remember(deck),
            "deck": deck_to_dict(deck),
            "name": suggested_name(deck),
            **_warnings(deck, self.store),
        }

    def entry(self, tid: Any, player_id: Any) -> dict[str, Any]:
        """A tournament standing's deck as an unsaved preview, so a top list can be analysed or compared."""
        deck = analyses.entry_deck(self.snapshot(), require_text(tid, "tid"), require_text(player_id, "player"))
        return {
            "token": self.previews.remember(deck),
            "deck": deck_to_dict(deck),
            "name": suggested_name(deck),
            **_warnings(deck, self.store),
        }

    def create_deck(self, *, source: Any = None, ref: DeckRef | None = None, name: Any) -> dict[str, Any]:
        """Save a deck as the owner's own at version 1: read from ``source``, or copied from a deck ``ref`` names."""
        if (source is None) == (ref is None):
            raise bad_input("give exactly one of source (a link or text) or a deck reference to copy")
        if ref is not None:
            _, deck, origin = self.resolve(ref)
            note = f"copy of {origin['name']} version {origin['version']}" if origin["kind"] == "saved" else None
        else:
            deck, note = _read_source(source, self.fetch), None
        warnings = _warnings(deck, self.store)
        saved = self.decks.create(require_text(name, "name"), deck, source=note, legal=warnings["legal"])
        return {"deck_id": saved.deck_id, **saved.summary(), **warnings}

    def save_version(self, deck_id: str, deck: Any, *, base_version: Any, note: Any) -> dict[str, Any]:
        """The page's working copy saved as the next version, refused when the deck moved on since ``base_version``."""
        working = deck_from_body(deck)
        warnings = _warnings(working, self.store)
        saved = self.decks.save_version(
            deck_id,
            working,
            note=require_text(note, "note", NOTE_MEANING),
            base_version=require_whole(base_version, "base_version"),
            legal=warnings["legal"],
        )
        return _saved(deck_id, saved, warnings)

    def edit(self, deck_id: str, operation: Any, *, base_version: Any, note: Any = None) -> dict[str, Any]:
        """One edit applied to the latest version and saved as a new version."""
        latest = self._load(deck_id, None)
        base = require_whole(base_version, "base_version")
        if base != latest.number:
            raise StaleBaseVersion(deck_id, base)
        result = apply_edit_operation(latest.deck, self.store, operation)
        saved = self.decks.save_version(
            deck_id,
            result.deck,
            note=require_text(note, "note", NOTE_MEANING) if note else describe_edit(operation),
            base_version=base,
            legal=result.legal,
        )
        return _saved(deck_id, saved, _legality(result))

    def preview_edit(self, deck: Any, operation: Any) -> dict[str, Any]:
        """One edit applied to a deck the page submitted, with its warnings; nothing is saved."""
        result = apply_edit_operation(deck_from_body(deck), self.store, operation)
        return {"deck": deck_to_dict(result.deck), **_legality(result)}

    def revert(self, deck_id: str, to_version: Any, *, base_version: Any) -> dict[str, Any]:
        target = self._load(deck_id, require_whole(to_version, "to_version"))
        warnings = _warnings(target.deck, self.store)
        saved = self.decks.revert(
            deck_id, target.number, base_version=require_whole(base_version, "base_version"), legal=warnings["legal"]
        )
        return _saved(deck_id, saved, warnings)

    def rename(self, deck_id: str, name: Any) -> dict[str, Any]:
        self._info(deck_id)
        self.decks.rename(deck_id, require_text(name, "name"))
        self._cache.clear()  # cached provenance carries the old name
        return {"deck": self.decks.get(deck_id).to_dict()}

    def delete(self, deck_id: str, confirm_id: Any) -> dict[str, Any]:
        self._info(deck_id)
        if not isinstance(confirm_id, str):
            raise bad_input("confirm_id must be the deck id, typed again")
        self.decks.delete(deck_id, confirm_id=confirm_id)
        self._cache.clear()
        return {"deleted": deck_id}

    def search(self, ref: DeckRef, filters: Filters, text: str) -> dict[str, Any]:
        """Local card suggestions for "add a card": names known locally, prefix before substring, by play rate."""
        pinned, deck, origin = self.resolve(ref)
        if not text.strip():
            raise bad_input("q is required: the start of a card name")
        rates = self._cached("play rates", (pinned,), filters, None, lambda snapshot: _play_rates(snapshot, deck, filters))
        hits = suggest_names(text, search_candidates(deck, self.store, rates))
        return {"query": text.strip(), "deck": origin, "hits": [{"name": hit.name, "play_rate": hit.play_rate} for hit in hits]}

    # --- suggestions -------------------------------------------------------------------------

    def list_suggestions(self, deck_id: str, status: str | None) -> dict[str, Any]:
        self._info(deck_id)
        listing = self.suggestions.list_suggestions(deck_id, status)
        return {"suggestions": [item.to_dict() for item in listing.suggestions], "damaged": list(listing.damaged)}

    def create_suggestion(self, deck_id: str, body: Any) -> dict[str, Any]:
        self._info(deck_id)
        if not isinstance(body, dict):
            raise bad_input("the body must be an object")
        suggestion = self.suggestions.create(
            deck_id,
            require_whole(body.get("base_version"), "base_version"),
            _card_or_none(body, "card_out"),
            _card_or_none(body, "card_in"),
            reason=require_text(body.get("reason"), "reason"),
            author=require_text(body["author"], "author") if "author" in body else "owner",
        )
        return suggestion.to_dict()

    def apply_suggestion(self, deck_id: str, suggestion_id: str) -> dict[str, Any]:
        self._info(deck_id)
        return self.suggestions.apply(deck_id, suggestion_id, self.store).to_dict()

    def dismiss_suggestion(self, deck_id: str, suggestion_id: str, body: Any) -> dict[str, Any]:
        self._info(deck_id)
        note = body.get("note") if isinstance(body, dict) else None
        if note is not None and not isinstance(note, str):
            raise bad_input("note must be text")
        return self.suggestions.dismiss(deck_id, suggestion_id, note=note).to_dict()

    # --- analyses ----------------------------------------------------------------------------

    def ratings(self, ref: DeckRef, filters: Filters) -> dict[str, Any]:
        pinned, deck, origin = self.resolve(ref)
        return self._cached(
            "ratings", (pinned,), filters, None,
            lambda snapshot: analyses.ratings_payload(deck, origin, snapshot, self.store, self.combo_cache, self.fetch, filters),
        )

    def legacy_summary(self, filters: Filters) -> dict[str, Any]:
        from cedh_brain.field.field import windowed
        from cedh_brain.page import summary_data

        snapshot = windowed(self.snapshot(), filters.since_days, filters.min_players)
        payload = summary_data(snapshot, revision=self.revision())
        payload["filters"] = filters.to_dict()
        payload["sample"] = self.snapshot_path.name != "tournaments.duckdb"
        payload["stale"] = False
        return payload

    def legacy_commander(self, name: str, filters: Filters) -> dict[str, Any] | None:
        from cedh_brain.field.field import windowed
        from cedh_brain.page import commander_data

        snapshot = windowed(self.snapshot(), filters.since_days, filters.min_players)
        payload = commander_data(snapshot, name)
        if payload is None:
            return None
        payload["filters"] = filters.to_dict()
        payload["revision"] = self.revision()
        payload["credit"] = self.snapshot().credit
        return payload

    def summary(self, ref: DeckRef, filters: Filters) -> dict[str, Any]:
        pinned, deck, origin = self.resolve(ref)
        return self._cached(
            "summary", (pinned,), filters, None,
            lambda snapshot: analyses.summary_payload(deck, origin, snapshot, self.store, filters),
        )

    def stats(self, ref: DeckRef, filters: Filters) -> dict[str, Any]:
        pinned, deck, origin = self.resolve(ref)
        return self._cached(
            "stats", (pinned,), filters, None,
            lambda snapshot: analyses.stats_payload(deck, origin, snapshot, self.store, self.combo_cache, self.fetch, filters),
        )

    def deck_combos(self, ref: DeckRef, filters: Filters) -> dict[str, Any]:
        pinned, deck, origin = self.resolve(ref)
        return self._cached(
            "combos", (pinned,), filters, None,
            lambda snapshot: analyses.deck_combos_payload(deck, origin, snapshot, self.combo_cache, self.fetch, filters),
        )

    def package(
        self,
        filters: Filters,
        *,
        commanders: tuple[str, ...] | None,
        ref: DeckRef | None,
        include: tuple[str, ...],
        exclude: tuple[str, ...],
        any_: tuple[str, ...],
    ) -> dict[str, Any]:
        pinned, deck = (None, None) if ref is None else self.resolve(ref)[:2]
        inputs = (None if commanders is None else sorted(commanders), include, exclude, any_)
        return self._cached(
            "package", () if pinned is None else (pinned,), filters, inputs,
            lambda snapshot: analyses.package_payload(
                snapshot, filters, commanders=commanders, deck=deck, include=include, exclude=exclude, any_=any_
            ),
        )

    def replay(
        self, filters: Filters, commanders: tuple[str, ...], *, cutoff: int | None, pod: tuple[str, ...]
    ) -> dict[str, Any]:
        return self._cached(
            "replay", (), filters, (commanders, cutoff, pod),
            lambda snapshot: analyses.replay_payload(
                snapshot, filters, commanders, cutoff=cutoff, pod=pod, store=self.store, revision=self.revision()
            ),
        )

    def alternatives(self, filters: Filters, commanders: tuple[str, ...], *, build_label: str | None) -> dict[str, Any]:
        return self._cached(
            "alternatives", (), filters, (commanders, build_label),
            lambda snapshot: analyses.alternatives_payload(
                snapshot, filters, commanders, build_label=build_label, store=self.store
            ),
        )

    def draft(
        self,
        filters: Filters,
        commanders: tuple[str, ...],
        *,
        build_label: str | None,
        locked: tuple[str, ...],
        role_floors: dict[str, int] | None,
    ) -> dict[str, Any]:
        return self._cached(
            "draft", (), filters, (commanders, build_label, locked, tuple(sorted((role_floors or {}).items()))),
            lambda snapshot: analyses.draft_payload(
                snapshot, filters, commanders, build_label=build_label, locked=locked, role_floors=role_floors, store=self.store
            ),
        )

    def meta_index(self, filters: Filters, query: str, offset: int, sort: str) -> dict[str, Any]:
        return self._cached(
            "meta", (), filters, (query, offset, sort),
            lambda snapshot: analyses.meta_index_payload(snapshot, filters, query=query, offset=offset, sort=sort),
        )

    def meta_commander(
        self, filters: Filters, commanders: tuple[str, ...], *, latest_per_pilot: bool, place_max: int | None
    ) -> dict[str, Any]:
        return self._cached(
            "meta-commander", (), filters, (commanders, latest_per_pilot, place_max),
            lambda snapshot: analyses.meta_commander_payload(
                snapshot, filters, commanders, latest_per_pilot=latest_per_pilot, place_max=place_max
            ),
        )

    def threat(self, filters: Filters, labels: tuple[str, ...]) -> dict[str, Any]:
        return self._cached(
            "threat", (), filters, labels,
            lambda snapshot: analyses.threat_payload(snapshot, self.combo_cache, self.fetch, filters, labels),
        )

    def compare(self, filters: Filters, first: DeckRef, second: DeckRef) -> dict[str, Any]:
        first_pinned, first_deck, _ = self.resolve(first)
        second_pinned, second_deck, _ = self.resolve(second)
        return self._cached(
            "compare", (first_pinned, second_pinned), filters, None,
            lambda snapshot: analyses.compare_payload(
                first_deck, second_deck, snapshot, self.store, self.combo_cache, self.fetch, filters
            ),
        )

    def card(self, ref: DeckRef, filters: Filters, name: str) -> dict[str, Any]:
        pinned, deck, _ = self.resolve(ref)
        return self._cached(
            "card", (pinned,), filters, name,
            lambda snapshot: analyses.card_payload(deck, name, snapshot, self.store, filters),
        )

    # --- saved deck lookups ------------------------------------------------------------------

    def _info(self, deck_id: str | None):
        try:
            return self.decks.get(deck_id or "")
        except UnknownDeck as error:
            raise not_found("deck", error.deck_id) from error

    def _load(self, deck_id: str | None, version: int | None) -> DeckVersion:
        self._info(deck_id)
        return self.decks.load(deck_id, version)


# --- helpers --------------------------------------------------------------------------------

def _read_source(source: Any, fetch: Callable) -> Deck:
    """Any ``load_deck`` source; a deck that cannot be read is a 422 with the importer's reason."""
    if not isinstance(source, str) or not source.strip():
        raise bad_input("source is required: a link or pasted text")
    try:
        deck = load_deck(source, fetch)
    except ImportFailed as error:
        raise unloadable(str(error)) from error
    if not deck.commanders and not deck.cards:
        raise unloadable("no cards could be read from it; paste a decklist with one card per line, such as `1 Sol Ring`")
    return deck


def suggested_name(deck: Deck) -> str:
    """A name to offer when the owner saves the deck: the commander label, else a plain default."""
    if deck.commanders:
        return commander_label(entry.name for entry in deck.commanders)
    return "New deck"


def _warnings(deck: Deck, store: Any) -> dict[str, Any]:
    """A deck's legality as plain data; when the card data cannot be had, it is unknown with the reason, not legal."""
    try:
        return _legality(EditResult(deck, tuple(legality_warnings(deck, store))))
    except CardDataError as error:
        return {"warnings": None, "legal": None, "warnings_unavailable": str(error)}


def _legality(result: EditResult) -> dict[str, Any]:
    """The warnings of an edited deck as plain data."""
    return {"warnings": [warning.__dict__ for warning in result.warnings], "legal": result.legal, "warnings_unavailable": None}


def _saved(deck_id: str, saved: DeckVersion, extra: dict[str, Any]) -> dict[str, Any]:
    return {"deck_id": deck_id, **saved.summary(), **extra}


def _play_rates(snapshot: Snapshot, deck: Deck, filters: Filters) -> dict[str, float]:
    """The field play rate of each card the deck's commanders' decks hold; empty without a field."""
    if not deck.commanders:
        return {}
    field = build_field(
        snapshot,
        commander_names(entry.name for entry in deck.commanders),
        since_days=filters.since_days,
        min_players=filters.min_players,
    )
    return {name: stat.play_rate for name, stat in card_stats(field).items() if stat.play_rate is not None} if field else {}


def _card_or_none(body: dict[str, Any], key: str) -> str | None:
    value = body.get(key)
    if value is not None and not isinstance(value, str):
        raise bad_input(f"{key} must be a card name or null")
    return value
