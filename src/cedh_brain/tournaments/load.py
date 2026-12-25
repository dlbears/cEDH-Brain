"""Load the tournament database into the same records the field reports already read."""

from __future__ import annotations

from pathlib import Path

import duckdb

from cedh_brain.field.presentation import TOP_DECK_CREDIT, tournament_credit
from cedh_brain.snapshot import Standing, Tournament


def _shared(cache: dict[tuple, tuple], card: tuple) -> tuple:
    found = cache.get(card)
    if found is None:
        cache[card] = card
        return card
    return found


def _merge_tournament(base: Tournament, extra: Tournament) -> Tournament:
    """Standings from both files. A deck stored in only one of them is kept."""
    extra_by_id = {standing.player_id: standing for standing in extra.standings}
    standings = []
    seen = set()
    for standing in base.standings:
        other = extra_by_id.get(standing.player_id)
        if standing.cards is None and other is not None and other.cards is not None:
            standings.append(other)
        else:
            standings.append(standing)
        seen.add(standing.player_id)
    for standing in extra.standings:
        if standing.player_id not in seen:
            standings.append(standing)
    return Tournament(
        tid=base.tid,
        name=base.name or extra.name,
        started_at=base.started_at if base.started_at is not None else extra.started_at,
        top_cut=base.top_cut if base.top_cut is not None else extra.top_cut,
        standings=tuple(standings),
        cut_player_ids=base.cut_player_ids | extra.cut_player_ids,
        cut_known=base.cut_known or extra.cut_known,
    )


def read_tournaments_many(paths: list[Path]) -> tuple[list[Tournament], str]:
    """Every tournament in ``paths``. The same tournament in two files is one record."""
    merged: dict[str, Tournament] = {}
    order: list[str] = []
    sources: set[str] = set()
    for path in paths:
        if not path.is_file():
            continue
        connection = duckdb.connect(str(path), read_only=True)
        try:
            for (source,) in connection.execute("select distinct source from tournaments").fetchall():
                if source:
                    sources.add(source)
        finally:
            connection.close()
        for tournament in read_tournaments(path)[0]:
            current = merged.get(tournament.tid)
            if current is None:
                merged[tournament.tid] = tournament
                order.append(tournament.tid)
            else:
                merged[tournament.tid] = _merge_tournament(current, tournament)
    return [merged[tid] for tid in order], tournament_credit(sources)


def read_tournaments(path: Path) -> tuple[list[Tournament], str]:
    """The tournaments in ``path`` and the credit line for the sources they came from."""
    if not path.is_file():
        return [], TOP_DECK_CREDIT
    connection = duckdb.connect(str(path), read_only=True)
    try:
        sources = [row[0] for row in connection.execute("select distinct source from tournaments").fetchall()]
        credit = tournament_credit(sources)
        card_cache: dict[tuple, tuple] = {}
        cards: dict[tuple, list] = {}
        for tid, player_id, name, scryfall_id, count in connection.execute(
            "select tid, player_id, name, scryfall_id, count from standing_cards order by tid, player_id, position"
        ).fetchall():
            cards.setdefault((tid, player_id), []).append(_shared(card_cache, (name, scryfall_id, int(count))))
        commanders: dict[tuple, list[str]] = {}
        for tid, player_id, name in connection.execute(
            "select tid, player_id, name from standing_commanders order by tid, player_id, position"
        ).fetchall():
            commanders.setdefault((tid, player_id), []).append(name)
        standings: dict[str, list[Standing]] = {}
        for tid, player_id, player, wins, draws, losses, place in connection.execute(
            """
            select tid, player_id, player, wins, draws, losses, standing
            from standings
            order by tid, standing nulls last, player_id
            """
        ).fetchall():
            key = (tid, player_id)
            card_rows = cards.get(key)
            standings.setdefault(tid, []).append(
                Standing(
                    player=player,
                    player_id=player_id,
                    wins=wins,
                    draws=draws,
                    losses=losses,
                    commanders=tuple(commanders.get(key, ())),
                    cards=tuple(card_rows) if card_rows is not None else None,
                    place=place,
                )
            )
        cuts: dict[str, set[str]] = {}
        for tid, player_id in connection.execute("select tid, player_id from cuts").fetchall():
            cuts.setdefault(tid, set()).add(player_id)
        tournaments = []
        for tid, name, started_at, top_cut, cut_known in connection.execute(
            "select tid, name, started_at, top_cut, cut_known from tournaments"
        ).fetchall():
            tournaments.append(
                Tournament(
                    tid=tid,
                    name=name,
                    started_at=started_at,
                    top_cut=top_cut,
                    standings=tuple(standings.get(tid, ())),
                    cut_player_ids=frozenset(cuts.get(tid, ())),
                    cut_known=bool(cut_known),
                )
            )
        return tournaments, credit
    finally:
        connection.close()
