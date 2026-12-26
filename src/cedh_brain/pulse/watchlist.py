"""Editable commander watchlist. Monthly rankings never overwrite personal selections."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable

from cedh_brain.config import data_dir
from cedh_brain.pulse.keys import commander_key, nickname
from cedh_brain.pulse.seed import ARCHIVE_SEED, rank_commanders
from cedh_brain.pulse.windows import SEED_MIN_PLAYERS
from cedh_brain.snapshot import Snapshot

WATCHLIST_NAME = "watchlist.json"


@dataclass
class Watch:
    commander_key: str
    enabled: bool = True
    pinned: bool = False
    paused: bool = False
    top_n: int = 5
    min_players: int = SEED_MIN_PLAYERS
    nickname: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class VersionPin:
    commander_key: str
    deck_id: str
    version: int | None  # None follows the latest saved version

    def to_dict(self) -> dict:
        return {"commander_key": self.commander_key, "deck_id": self.deck_id, "version": self.version}


class Watchlist:
    def __init__(self, watches: Iterable[Watch] | None = None, pins: Iterable[VersionPin] | None = None) -> None:
        self._watches: dict[str, Watch] = {}
        for watch in watches or ():
            self._watches[watch.commander_key] = watch
        self._pins: list[VersionPin] = list(pins or ())
        self._ranking: tuple = ()

    @classmethod
    def seed(cls, snapshot: Snapshot, *, top_n: int = 5, min_players: int = SEED_MIN_PLAYERS) -> Watchlist:
        rows = rank_commanders(snapshot, top_n=top_n, min_players=min_players)
        watches = [
            Watch(commander_key=row.commander_key, nickname=row.nickname, top_n=top_n, min_players=min_players)
            for row in rows
        ]
        if not watches:
            watches = [Watch(commander_key=key, nickname=nickname(key), top_n=top_n, min_players=min_players) for key in ARCHIVE_SEED]
        return cls(watches)

    def all(self) -> tuple[Watch, ...]:
        pinned = [watch for watch in self._watches.values() if watch.pinned]
        rest = [watch for watch in self._watches.values() if not watch.pinned]
        return tuple(sorted(pinned, key=lambda watch: watch.commander_key) + sorted(rest, key=lambda watch: watch.commander_key))

    def active(self) -> tuple[Watch, ...]:
        return tuple(watch for watch in self.all() if watch.enabled and not watch.paused)

    def get(self, commander: str) -> Watch | None:
        return self._watches.get(commander_key(commander))

    def add(self, commander: str, **changes) -> Watch:
        key = commander_key(commander)
        watch = Watch(commander_key=key, nickname=nickname(key), **changes)
        self._watches[key] = watch
        return watch

    def remove(self, commander: str) -> None:
        key = commander_key(commander)
        self._watches.pop(key, None)
        self._pins = [pin for pin in self._pins if pin.commander_key != key]

    def update(self, commander: str, **changes) -> Watch:
        key = commander_key(commander)
        current = self._watches.get(key)
        if current is None:
            raise KeyError(key)
        watch = replace(current, **changes)
        self._watches[key] = watch
        return watch

    def pause(self, commander: str) -> Watch:
        return self.update(commander, paused=True)

    def pin(self, commander: str) -> Watch:
        return self.update(commander, pinned=True)

    def follow_version(self, commander: str, deck_id: str, version: int | None = None) -> VersionPin:
        """Follow the latest saved version, or pin one version. Several pins may sit side by side."""
        pin = VersionPin(commander_key(commander), deck_id, version)
        self._pins = [item for item in self._pins if not (item.deck_id == deck_id and item.version == version)]
        self._pins.append(pin)
        return pin

    def drop_deck(self, deck_id: str) -> None:
        """Removing a saved deck drops its comparisons. Commander watches stay."""
        self._pins = [pin for pin in self._pins if pin.deck_id != deck_id]

    def pins(self, commander: str | None = None) -> tuple[VersionPin, ...]:
        if commander is None:
            return tuple(self._pins)
        key = commander_key(commander)
        return tuple(pin for pin in self._pins if pin.commander_key == key)

    def apply_monthly_ranking(self, snapshot: Snapshot) -> None:
        """Record the ranking for display. Personal selections stay as they are."""
        top_n = max((watch.top_n for watch in self.all()), default=5)
        self._ranking = tuple(rank_commanders(snapshot, top_n=top_n))

    def ranking(self) -> tuple:
        return self._ranking

    def to_dicts(self) -> list[dict]:
        return [watch.to_dict() for watch in self.all()]

    def to_payload(self) -> dict:
        return {"watches": self.to_dicts(), "comparisons": [pin.to_dict() for pin in self._pins]}

    @classmethod
    def from_dicts(cls, rows: Iterable[dict]) -> Watchlist:
        watches = []
        for row in rows:
            watches.append(
                Watch(
                    commander_key=commander_key(row["commander_key"]),
                    enabled=bool(row.get("enabled", True)),
                    pinned=bool(row.get("pinned", False)),
                    paused=bool(row.get("paused", False)),
                    top_n=int(row.get("top_n", 5)),
                    min_players=int(row.get("min_players", SEED_MIN_PLAYERS)),
                    nickname=row.get("nickname"),
                )
            )
        return cls(watches)

    @classmethod
    def from_payload(cls, payload: dict) -> Watchlist:
        watches = cls.from_dicts(payload.get("watches") or ())
        pins = [
            VersionPin(commander_key(row["commander_key"]), str(row["deck_id"]), row.get("version"))
            for row in payload.get("comparisons") or ()
        ]
        watches._pins = pins
        return watches


def watchlist_path(root: Path | None = None) -> Path:
    return (data_dir() if root is None else Path(root)) / "pulse" / WATCHLIST_NAME


def save_watchlist(watchlist: Watchlist, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(watchlist.to_payload(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_watchlist(path: Path, snapshot: Snapshot | None = None) -> Watchlist:
    if not path.is_file():
        return Watchlist.seed(snapshot) if snapshot is not None else Watchlist()
    payload = json.loads(path.read_text(encoding="utf-8"))
    return Watchlist.from_payload(payload)
