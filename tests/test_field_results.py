import dataclasses

from cedh_brain.field.results import BEST_RESULTS_LIMIT, best_results
from tests.helpers_field import entry, field_of, KINNAN


def cut_entry(i, *, wins=3, size=16, name="Event", cut=True, cards=frozenset({"A"}), record=True):
    base = entry(i, cards, wins, 5, cut=cut, player=f"p{i}", record=record)
    return dataclasses.replace(base, tournament_size=size, tournament_name=name, player_name=f"Player {i}")


def test_only_matching_decks_that_made_a_known_cut_are_results():
    field = field_of(
        [
            cut_entry(0, cut=True),
            cut_entry(1, cut=False),
            cut_entry(2, cut=None),
            cut_entry(3, cut=True, cards=frozenset({"B"})),
        ]
    )
    results = best_results(field, include=["A"])
    assert [r.player_name for r in results] == ["Player 0"]


def test_results_are_ordered_by_size_then_wins_then_tournament_name():
    field = field_of(
        [
            cut_entry(0, size=16, wins=2, name="Beta"),
            cut_entry(1, size=32, wins=0, name="Zulu"),
            cut_entry(2, size=16, wins=3, name="Alpha"),
            cut_entry(3, size=16, wins=3, name="Beta"),
        ]
    )
    names = [(r.tournament_size, r.wins, r.tournament_name) for r in best_results(field, include=["A"])]
    assert names == [(32, 0, "Zulu"), (16, 3, "Alpha"), (16, 3, "Beta"), (16, 2, "Beta")]


def test_an_unknown_record_ranks_after_every_known_record_of_its_size():
    field = field_of([cut_entry(0, wins=0, record=True), cut_entry(1, record=False)])
    results = best_results(field, include=["A"])
    assert [r.player_name for r in results] == ["Player 0", "Player 1"]
    assert results[1].wins is None


def test_at_most_ten_results_are_listed():
    field = field_of([cut_entry(i) for i in range(BEST_RESULTS_LIMIT + 3)])
    assert len(best_results(field, include=["A"])) == BEST_RESULTS_LIMIT == 10


def test_each_result_carries_the_tournament_player_size_and_record():
    field = field_of([cut_entry(0, wins=2, size=40, name="Event X")])
    (result,) = best_results(field, include=["A"])
    assert (result.tournament_name, result.tournament_size, result.player_name) == ("Event X", 40, "Player 0")
    assert (result.wins, result.draws, result.losses) == (2, 0, 3)
    assert result.started_at is not None


# --- the commander's best tournament lists, with quantities kept for compare ---

from cedh_brain.snapshot import Standing, Tournament
from cedh_brain.field.results import best_lists
from tests.helpers_field import NOW

OTHER = "Some Other Commander"


def _deck(commanders, player, tid, wins, size, cards=(("Sol Ring", None, 1), ("Mana Vault", None, 1))):
    holding = tuple(cards) + tuple(("Forest", None, 1) for _ in range(99 - sum(count for _, _, count in cards)))
    fillers = tuple(Standing(f"filler {n}", f"id-fill-{tid}-{n}", 1, 0, 2, (), None) for n in range(size - 1))
    return Tournament(tid, f"T {tid}", NOW, None, (
        Standing(player, f"id-{player}", wins, 0, 5 - wins if wins is not None else None, tuple(commanders), holding),
    ) + fillers, frozenset())


def test_best_lists_order_by_tournament_size_then_wins():
    from cedh_brain.snapshot import Snapshot
    from pathlib import Path
    snapshot = Snapshot(Path("unused"), [
        _deck([KINNAN], "ana", "t1", 5, 60),
        _deck([KINNAN], "bob", "t2", 5, 100),
        _deck([KINNAN], "cat", "t3", 4, 100),
    ])
    lists = best_lists(snapshot, [KINNAN], since_days=None)
    assert [item.player_name for item in lists] == ["bob", "cat", "ana"]  # larger tournaments first, then more wins
    assert lists[0].tournament_size == 100


def test_best_lists_keep_quantities_and_commanders_and_limit():
    from cedh_brain.snapshot import Snapshot
    from pathlib import Path
    snapshot = Snapshot(Path("unused"), [
        _deck([KINNAN], "ana", "t1", 5, 60, cards=(("Sol Ring", None, 1), ("Mana Vault", None, 2))),
        _deck([OTHER], "zoe", "t4", 5, 200),
    ])
    lists = best_lists(snapshot, [KINNAN], since_days=None, limit=1)
    assert len(lists) == 1, lists
    top = lists[0]
    assert top.commanders == (KINNAN,)
    assert ("Mana Vault", 2) in top.cards
    text = top.source_text()
    assert text.startswith("// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n")
    assert "2 Mana Vault" in text


def test_a_standing_without_a_full_deck_is_not_listed_and_unknown_records_come_last():
    from cedh_brain.snapshot import Snapshot, Standing
    from pathlib import Path
    snapshot = Snapshot(Path("unused"), [
        _deck([KINNAN], "ana", "t1", 5, 60),
        Tournament("t2", "T t2", NOW, None, (
            Standing("incomplete", "id-incomplete", 5, 0, 0, (KINNAN,), (("Sol Ring", None, 1),)),
        ), frozenset()),
        _deck([KINNAN], "dan", "t3", None, 60),
    ])
    lists = best_lists(snapshot, [KINNAN], since_days=None)
    assert [item.player_name for item in lists] == ["ana", "dan"]


def test_basics_and_commanders_never_enter_a_best_list_and_cut_follows_the_tournament():
    from cedh_brain.snapshot import Snapshot, Standing, Tournament
    from pathlib import Path
    full = tuple(("Forest", None, 1) for _ in range(98))
    cut_ids = frozenset({"id-ana"})
    tournaments = [
        Tournament("t1", "T t1", NOW, 4, (
            Standing("ana", "id-ana", 5, 0, 0, (KINNAN,), (("Sol Ring", None, 1),) + full),
            Standing("filler", "id-f1", 1, 0, 2, (), None),
        ) + tuple(Standing(f"f{n}", f"id-f{n}", 1, 0, 2, (), None) for n in range(2, 60)), cut_ids),
        Tournament("t2", "T t2", NOW, 4, (
            Standing("bob", "id-bob", 5, 0, 0, (KINNAN,), (("Sol Ring", None, 1),) + full),
        ) + tuple(Standing(f"f{n}", f"id-f{n}", 1, 0, 2, (), None) for n in range(99)), cut_ids),
        Tournament("t3", "T t3", NOW, 4, (
            Standing("cat", "id-cat", 5, 0, 0, (KINNAN,), (("Sol Ring", None, 1),) + full),
        ) + tuple(Standing(f"f{n}", f"id-f{n}", 1, 0, 2, (), None) for n in range(99)), frozenset(), False),
    ]
    snapshot = Snapshot(Path("unused"), tournaments)
    lists = {item.player_name: item for item in best_lists(snapshot, [KINNAN], since_days=None)}
    assert all(name not in dict(lists["ana"].cards) for name in ("Forest", KINNAN))
    assert lists["ana"].cut is True and lists["bob"].cut is False  # bob did not make the known cut
    assert lists["cat"].cut is None  # the tournament's cut is unknown here, so no cut is claimed
