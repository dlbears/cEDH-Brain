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
        for tid, player_id, player, wins, draws, losses in connection.execute(
            """
            select tid, player_id, player, wins, draws, losses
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
