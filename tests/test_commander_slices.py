"""30-day commander slices. No test here talks to the network."""

from pathlib import Path

from cedh_brain.field.slices import NO_DATED_DECK, commander_slices
from cedh_brain.fieldstats import window_coverage
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from cedh_brain.windows import DAY_SECONDS

KINNAN = "Kinnan, Bonder Prodigy"
OTHER = "Tymna the Weaver"
NOW = 1_800_000_000
WIDTH = 30 * DAY_SECONDS


def cards(count):
    return tuple(("Sol Ring", None, 1) for _ in range(count))


def standing(name, commanders, wins, draws, losses):
    return Standing(name, f"id-{name}", wins, draws, losses, tuple(commanders), cards(100 - len(commanders)))


def event(tid, started, rows):
    return Tournament(tid, tid, started, None, tuple(rows), frozenset(), cut_known=False)


def test_slices_follow_the_package_edges_and_keep_every_step():
    newest = event("new", NOW, (
        standing("ada", (KINNAN,), 2, 1, 1),
        standing("bea", (OTHER,), 1, 0, 3),
        Standing("no-list", "id-no-list", 1, 0, 0, (), None),
    ))
    boundary = event("edge", NOW - WIDTH, (standing("cy", (KINNAN,), 0, 2, 2),))
    older = event("old", NOW - WIDTH - 1, (standing("dee", (KINNAN,), 1, 0, 3),))
    later = event("later", NOW + DAY_SECONDS, (standing("eve", (OTHER,), 3, 0, 0),))
    undated = Tournament("none", "none", None, None, (standing("fin", (KINNAN,), 1, 0, 1),), frozenset(), cut_known=False)
    window = Snapshot(Path("unused"), [newest, boundary, older, later, undated])
    result = commander_slices(window, [KINNAN])
    assert result.undated_decks == 1
    assert result.reason is None
    assert len(result.slices) == 2
    recent, previous = result.slices[1], result.slices[0]
    assert recent.decks == 2 and previous.decks == 1
    assert recent.wins == 2 and recent.draws == 3 and recent.games == 8
    assert recent.win_rate.value == 2 / 8 and recent.draw_rate.value == 3 / 8
    assert recent.meta_share.numerator == 2 and recent.meta_share.denominator == 3
    assert previous.win_rate.value == 1 / 4 and previous.draw_rate.value == 0
    assert "low" not in recent.to_dict()["win_rate"]
    covered = window_coverage(window, [KINNAN])
    assert covered.known_cut_tournaments == 0
    assert covered.commander_entries == 4  # ada, cy, dee, and the undated fin; eve is another commander


def test_a_first_place_standing_does_not_fill_a_cut():
    winner = standing("ada", (KINNAN,), 4, 0, 0)
    event_row = Tournament("t", "Cup", NOW, None, (winner,), frozenset(), cut_known=False)
    covered = window_coverage(Snapshot(Path("unused"), [event_row]), [KINNAN])
    assert covered.known_cut_tournaments == 0
    assert covered.complete_decks == 1


def test_no_dated_deck_is_n_a():
    undated = Tournament("none", "none", None, None, (standing("ada", (KINNAN,), 1, 0, 1),), frozenset())
    result = commander_slices(Snapshot(Path("unused"), [undated]), [KINNAN])
    assert result.reason == NO_DATED_DECK
    assert result.slices == ()
    assert result.to_dict()["slices"] == []
