"""Read-only audit of a local tournament bundle. No network, and no player names in the report."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from cedh_brain.config import tournament_bundle
from cedh_brain.snapshot import Snapshot, is_complete
from cedh_brain.tournaments.load import read_tournaments_many


@dataclass(frozen=True)
class BundleAudit:
    events: int
    entries: int
    named: int
    complete: int
    positive_cuts: int
    zero_cuts: int
    unknown_cuts: int
    cut_memberships: int
    duplicate_events: int
    missing_player_ids: int
    unresolved_commanders: int
    size_mismatches: int
    sources: dict[str, int]
    last_event: int | None
    files: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "events": self.events,
            "entries": self.entries,
            "named": self.named,
            "complete": self.complete,
            "positive_cuts": self.positive_cuts,
            "zero_cuts": self.zero_cuts,
            "unknown_cuts": self.unknown_cuts,
            "cut_memberships": self.cut_memberships,
            "duplicate_events": self.duplicate_events,
            "missing_player_ids": self.missing_player_ids,
            "unresolved_commanders": self.unresolved_commanders,
            "size_mismatches": self.size_mismatches,
            "sources": self.sources,
            "last_event": self.last_event,
            "files": list(self.files),
            "basis": "exact",
        }


def audit_bundle(path: Path) -> BundleAudit:
    """Count coverage, cut states and discrepancies in the files ``path`` names."""
    files = [file for file in tournament_bundle(path) if file.is_file()]
    if path.suffix == ".duckdb":
        tournaments, _credit = read_tournaments_many(files) if files else ([], "")
        snapshot = Snapshot(path, tournaments)
    else:
        snapshot = Snapshot(path)
        files = [path] if path.is_file() else []
    loaded = snapshot.tournaments()
    entries = [standing for tournament in loaded for standing in tournament.standings]
    tids = [tournament.tid for tournament in loaded]
    duplicate_events = sum(count - 1 for count in Counter(tids).values() if count > 1)
    sources: Counter[str] = Counter()
    size_mismatches = 0
    for file in files:
        if file.name == "tournament-cuts.duckdb":
            continue
        import duckdb

        connection = duckdb.connect(str(file), read_only=True)
        try:
            for (source,) in connection.execute("select source from tournaments").fetchall():
                if source:
                    sources[str(source)] += 1
            catalog = {
                tid: count
                for tid, count in connection.execute("select tid, player_count from catalog").fetchall()
            }
        except Exception:
            catalog = {}
        finally:
            connection.close()
        for tournament in loaded:
            listed = catalog.get(tournament.tid)
            if listed is not None and listed != len(tournament.standings):
                size_mismatches += 1
    span = snapshot.span()
    return BundleAudit(
        events=len(loaded),
        entries=len(entries),
        named=sum(1 for standing in entries if standing.commanders),
        complete=sum(1 for standing in entries if is_complete(standing)),
        positive_cuts=sum(1 for tournament in loaded if tournament.cut_known and tournament.top_cut),
        zero_cuts=sum(1 for tournament in loaded if tournament.cut_known and not tournament.top_cut),
        unknown_cuts=sum(1 for tournament in loaded if not tournament.cut_known),
        cut_memberships=sum(len(tournament.cut_player_ids) for tournament in loaded if tournament.cut_known and tournament.top_cut),
        duplicate_events=duplicate_events,
        missing_player_ids=sum(1 for standing in entries if not standing.player_id),
        unresolved_commanders=sum(1 for standing in entries if not standing.commanders),
        size_mismatches=size_mismatches,
        sources=dict(sources),
        last_event=None if span is None else span[1],
        files=tuple(file.name for file in files),
    )
