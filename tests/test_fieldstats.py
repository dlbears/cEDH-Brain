import pytest

from cedh_brain.fieldstats import (
    EntryStats,
    commander_entries,
    conversion_rate,
    coverage,
    draw_rate,
    window_coverage,
    conversion_score,
    deck_entries,
    entry_stats,
    is_reliable,
    meta_share,
    selection_gap,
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
    assert entry_stats(pairs) == EntryStats(
        entries=2, wins=4, draws=1, losses=3, top_cuts=2, expected_top_cuts=4.0, known_cut_entries=2
    )


def test_expected_top_cuts_count_only_tournaments_with_a_cut():
    field = [standing("a", KINNAN), standing("b", OTHER), standing("c", OTHER), standing("d", OTHER)]
    pairs = [(tournament("t1", field, 2), standing("a", KINNAN))]
    assert entry_stats(pairs).expected_top_cuts == 0.5


def test_win_rate_counts_draws_in_the_denominator():
    assert win_rate(EntryStats(1, 2, 1, 1, 0, 0.0)) == 0.5


def test_draw_rate_uses_the_same_games_as_the_win_rate():
    stats = EntryStats(1, 2, 1, 1, 0, 0.0)
    assert draw_rate(stats) == 0.25
    assert win_rate(stats) == 0.5


def test_a_first_place_standing_is_not_a_known_top_cut(tmp_path):
    winner = standing("a", KINNAN, 4, 0, 0)
    event = Tournament("t1", "Cup", 1_700_000_000, None, (winner,), frozenset(), cut_known=False)
    snapshot = Snapshot(tmp_path / "s.jsonl.gz", [event])
    covered = window_coverage(snapshot, [KINNAN])
    assert covered.known_cut_tournaments == 0
    assert covered.commander_entries == 1
    stats = entry_stats(commander_entries(snapshot, [KINNAN]))
    assert conversion_rate(stats) is None
    assert selection_gap(snapshot) is None


def test_rates_are_none_instead_of_dividing_by_zero():
    empty = EntryStats(0, 0, 0, 0, 0, 0.0)
    assert win_rate(empty) is None
    assert conversion_rate(empty) is None
    assert conversion_score(EntryStats(5, 0, 0, 0, 1, 0.0)) is None


def test_rates_use_their_stated_formulas():
    stats = EntryStats(10, 4, 1, 5, 3, 2.5, known_cut_entries=10)
    assert conversion_rate(stats) == 0.3
    assert conversion_score(stats) == 120.0


def test_commander_entries_and_meta_share_from_a_snapshot(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    full = standing("a", KINNAN)
    with_card = Standing("b", "b", 0, 0, 0, (KINNAN,), (("Forest", "0c", 98), ("Sol Ring", "id", 1)))
    no_deck = Standing("c", "c", 0, 0, 0, (KINNAN,), None)
    snapshot.merge([tournament("t1", [full, with_card, no_deck, standing("d", OTHER)])])
    assert len(commander_entries(snapshot, {KINNAN})) == 3
    assert meta_share(snapshot, {KINNAN}) == 0.75


def test_a_commander_nobody_ran_has_no_entries(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    assert commander_entries(snapshot, {KINNAN}) == []
    assert entry_stats([]) is None
    assert meta_share(snapshot, {KINNAN}) == 0.0


def test_reliability_needs_30_entries():
    assert is_reliable(29) is False
    assert is_reliable(30) is True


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


def test_a_cut_that_was_not_reported_is_unknown_not_a_miss(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    unreported = Tournament("t1", "Cup", 1_700_000_000, 4, (standing("a", KINNAN),), frozenset(), cut_known=False)
    snapshot.merge([unreported])
    stats = entry_stats(commander_entries(snapshot, {KINNAN}))
    assert stats.expected_top_cuts == 0.0
    assert stats.top_cuts == 0
    assert stats.cut_unknown == 1
    assert conversion_score(stats) is None


def test_conversion_rate_leaves_unknown_cuts_out_of_its_denominator(tmp_path):
    stats = EntryStats(
        entries=4, wins=0, draws=0, losses=0, top_cuts=1, expected_top_cuts=1.0, known_cut_entries=2, cut_unknown=2
    )
    assert conversion_rate(stats) == 0.5
    assert conversion_rate(EntryStats(2, 0, 0, 0, 0, 0.0, 0, 2)) is None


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


def test_selection_gap_is_none_when_no_entry_has_a_deck(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    snapshot.merge([tournament("t1", [Standing("a", "a", 0, 0, 0, (), None)], 4, {"a"})])
    assert selection_gap(snapshot) is None


def test_selection_gap_win_rate_counts_draws_and_losses_in_its_denominator(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    covered = standing("a", KINNAN, 2, 1, 3)
    snapshot.merge([tournament("t1", [covered], 4, {"a"})])
    assert selection_gap(snapshot)["covered win rate"] == 2 / 6


def test_an_empty_field_with_a_declared_cut_adds_no_expected_top_cut():
    empty = Tournament("t1", "Cup", 1_700_000_000, 4, (), frozenset())
    assert entry_stats([(empty, standing("a", KINNAN))]).expected_top_cuts == 0


def test_meta_share_divides_by_entries_with_a_deck(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    deckless = Standing("b", "b", 0, 0, 0, (), None)
    snapshot.merge([tournament("t1", [standing("a", KINNAN), deckless])])
    assert meta_share(snapshot, {KINNAN}) == 1.0
    assert len(deck_entries(snapshot)) == 1


def test_conversion_counts_only_entries_from_tournaments_with_a_cut():
    pairs = [
        (tournament("t1", [standing("a", KINNAN)]), standing("a", KINNAN)),
        (tournament("t2", [standing("b", KINNAN)], 4, {"b"}), standing("b", KINNAN)),
    ]
    stats = entry_stats(pairs)
    assert stats.known_cut_entries == 1
    assert stats.cut_unknown == 0
    assert conversion_rate(stats) == 1.0


def test_cut_unknown_counts_only_declared_cuts_that_were_not_reported():
    reported = tournament("t1", [standing("a", KINNAN)], 4, {"a"})
    unreported = Tournament("t2", "t2", 1_700_000_000, 4, (standing("b", KINNAN),), frozenset(), cut_known=False)
    no_cut = tournament("t3", [standing("c", KINNAN)])
    pairs = [(reported, standing("a", KINNAN)), (unreported, standing("b", KINNAN)), (no_cut, standing("c", KINNAN))]
    stats = entry_stats(pairs)
    assert stats.known_cut_entries == 1
    assert stats.cut_unknown == 1


def test_entries_with_unknown_records_add_no_games():
    pairs = [
        (tournament("t1", [standing("a", KINNAN)]), Standing("a", "a", 2, 1, 1, (KINNAN,), (("Forest", "0c", 99),))),
        (tournament("t2", [standing("b", KINNAN)]), Standing("b", "b", None, None, None, (KINNAN,), (("Forest", "0c", 99),))),
    ]
    stats = entry_stats(pairs)
    assert (stats.wins, stats.draws, stats.losses) == (2, 1, 1)
    assert win_rate(stats) == 0.5


def test_a_record_with_any_unknown_part_adds_no_games():
    cards = (("Forest", "0c", 99),)
    pairs = [
        (tournament("t1", [standing("a", KINNAN)]), Standing("a", "a", 2, 1, 1, (KINNAN,), cards)),
        (tournament("t2", [standing("b", KINNAN)]), Standing("b", "b", 3, None, 0, (KINNAN,), cards)),
        (tournament("t3", [standing("c", KINNAN)]), Standing("c", "c", None, 2, 0, (KINNAN,), cards)),
        (tournament("t4", [standing("d", KINNAN)]), Standing("d", "d", 1, 0, None, (KINNAN,), cards)),
    ]
    stats = entry_stats(pairs)
    assert (stats.wins, stats.draws, stats.losses) == (2, 1, 1)


def test_commander_entries_match_the_exact_set_not_any_deck_sharing_a_name(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    pair = Standing("p", "p", 0, 0, 0, (KINNAN, OTHER), (("Forest", "0c", 98),))
    snapshot.merge(
        [
            tournament("t1", [pair, standing("a", KINNAN), standing("b", OTHER)]),
        ]
    )
    assert [standing_.player_id for _, standing_ in commander_entries(snapshot, {KINNAN, OTHER})] == ["p"]
    assert [standing_.player_id for _, standing_ in commander_entries(snapshot, {KINNAN})] == ["a"]
    assert [standing_.player_id for _, standing_ in commander_entries(snapshot, {OTHER})] == ["b"]


def test_commander_entries_and_meta_share_refuse_a_bare_string(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    with pytest.raises(TypeError, match="set of names"):
        commander_entries(snapshot, KINNAN)
    with pytest.raises(TypeError, match="set of names"):
        meta_share(snapshot, KINNAN)


def test_meta_share_counts_only_the_exact_set(tmp_path):
    snapshot = Snapshot(tmp_path / "s.jsonl.gz")
    pair = Standing("p", "p", 0, 0, 0, (KINNAN, OTHER), (("Forest", "0c", 98),))
    snapshot.merge([tournament("t1", [pair, standing("a", KINNAN)])])
    assert meta_share(snapshot, {KINNAN, OTHER}) == 0.5
    assert meta_share(snapshot, {KINNAN}) == 0.5
