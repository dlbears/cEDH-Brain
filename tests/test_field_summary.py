import math
from pathlib import Path

import pytest

from cedh_brain.field.estimates import normal_interval, ratio_estimate
from cedh_brain.field.field import build_field
from cedh_brain.field.summary import summarize
from cedh_brain.fieldstats import commander_entries, conversion_score, entry_stats, win_rate
from cedh_brain.snapshot import Snapshot, is_complete
from tests.helpers_field import KINNAN, NOW, entry, field_of

SAMPLE = Path(__file__).parent / "fixtures" / "field" / "kinnan-sample.jsonl.gz"


def test_summary_matches_entry_stats_on_the_kinnan_fixture():
    snapshot = Snapshot(SAMPLE)
    field = build_field(snapshot, {KINNAN}, since_days=None)
    pairs = [(t, s) for t, s in commander_entries(snapshot, {KINNAN}) if is_complete(s)]
    reference = entry_stats(pairs)
    summary = summarize(field)
    assert summary.decks == len(field) == reference.entries
    assert summary.games == reference.wins + reference.draws + reference.losses
    assert summary.win.value == pytest.approx(win_rate(reference))
    assert summary.conversion.value == pytest.approx(conversion_score(reference))
    assert summary.cuts == reference.top_cuts
    assert summary.expected_cuts == pytest.approx(reference.expected_top_cuts)
    assert summary.cut_entries == reference.known_cut_entries


def _items_field():
    return field_of(
        [
            entry(0, set(), 3, 5, cut=True, player="a"),
            entry(1, set(), 1, 5, cut=False, player="a"),
            entry(2, set(), 2, 4, cut=False, player="b"),
            entry(3, set(), 4, 5, cut=True, player="c"),
        ]
    )


def test_draw_rate_is_draws_over_the_same_games():
    import dataclasses

    drawn = dataclasses.replace(entry(0, set(), 1, 4, player="a"), draws=2, losses=1)
    other = dataclasses.replace(entry(1, set(), 3, 4, player="b"), draws=1, losses=0)
    summary = summarize(field_of([drawn, other]))
    assert summary.games == 8  # (1 + 2 + 1) + (3 + 1 + 0)
    assert summary.win.value == pytest.approx(4 / 8)
    assert summary.draw.value == pytest.approx(3 / 8)
    assert summary.draw.low is not None and summary.draw.high is not None


def test_interval_is_the_clustered_ratio_estimate():
    summary = summarize(_items_field())
    ratio = ratio_estimate([("a", 3, 5), ("a", 1, 5), ("b", 2, 4), ("c", 4, 5)])
    assert summary.win.value == pytest.approx(10 / 19)
    assert (summary.win.low, summary.win.high) == pytest.approx(normal_interval(ratio.value, math.sqrt(ratio.variance)))
    assert summary.players == 3 and summary.decks == 4 and summary.games == 19


def test_conversion_interval_uses_cut_size_over_tournament_size():
    summary = summarize(_items_field())  # top cut 4 of 16 players: each entry expects 0.25 of a cut
    ratio = ratio_estimate([("a", 1, 0.25), ("a", 0, 0.25), ("b", 0, 0.25), ("c", 1, 0.25)])
    assert summary.expected_cuts == pytest.approx(1.0)
    assert (summary.cuts, summary.cut_entries, summary.cut_rate) == (2, 4, 0.5)
    assert summary.conversion.value == pytest.approx(100 * ratio.value)
    low, high = normal_interval(ratio.value, math.sqrt(ratio.variance))
    assert (summary.conversion.low, summary.conversion.high) == pytest.approx((100 * low, 100 * high))


def test_unknown_records_add_no_games_and_unknown_cuts_no_conversion():
    summary = summarize(field_of([entry(0, set(), 3, 5, record=False, player="a"), entry(1, set(), 1, 5, player="b")]))
    assert summary.decks == 2 and summary.games == 5
    assert summary.win.value == pytest.approx(0.2)
    assert summary.cut_entries == 0
    assert summary.conversion.value is None and summary.conversion.low is None and summary.cut_rate is None


def test_one_player_has_a_figure_without_an_interval_and_no_conversion():
    summary = summarize(field_of([entry(0, set(), 3, 5, cut=True, player="a"), entry(1, set(), 1, 5, cut=False, player="a")]))
    assert summary.players == 1
    assert summary.win.value == pytest.approx(0.4) and summary.win.low is None and summary.win.high is None
    assert summary.conversion.value is None


def test_an_empty_field_is_all_none_and_zero_counts():
    summary = summarize(field_of([]))
    assert (summary.decks, summary.players, summary.games) == (0, 0, 0)
    assert summary.win.value is None and summary.conversion.value is None and summary.cut_rate is None


def test_basis_labels_counts_and_estimates():
    assert summarize(_items_field()).basis == "counted for the ratios, estimate for the intervals"


def test_an_entry_with_a_cut_but_no_cut_size_has_no_exposure():
    import dataclasses

    base = entry(0, set(), 3, 5, cut=True, player="a")
    summary = summarize(field_of([dataclasses.replace(base, top_cut=0), entry(1, set(), 1, 5, cut=False, player="b")]))
    assert summary.cut_entries == 1 and summary.cuts == 0


def test_an_entry_with_no_tournament_size_has_no_exposure():
    import dataclasses

    base = entry(0, set(), 3, 5, cut=True, player="a")
    summary = summarize(field_of([dataclasses.replace(base, tournament_size=0), entry(1, set(), 1, 5, cut=False, player="b")]))
    assert summary.cut_entries == 1


# --- the dashboard's commander summary: meta share and the plain-data form ---

from cedh_brain.snapshot import Standing, Tournament
from cedh_brain.field.summary import summarize_commanders

OTHER = "Some Other Commander"


def _deck(commanders, player="p", cards=None):
    if cards is None:
        cards = tuple(("Sol Ring", None, 1) for _ in range(99))
    return Standing(player, f"id-{player}", 3, 0, 2, tuple(commanders), cards)


def _snapshot(*tournaments):
    return Snapshot(Path("unused"), tournaments)


def test_meta_share_counts_matching_over_submitted_in_the_window():
    tids = [
        Tournament("t1", "T1", NOW, None, (
            _deck([KINNAN], "a"), _deck([KINNAN], "b"), _deck([OTHER], "c"),
        ), frozenset()),
        Tournament("t2", "T2", NOW - 5 * 86_400, None, (
            _deck([KINNAN], "d"), _deck([OTHER], "e"),
            Standing("nodeck", "id-nodeck", 1, 0, 4, (), None),
        ), frozenset()),
    ]
    summary = summarize_commanders(_snapshot(*tids), [KINNAN], since_days=None)
    share = summary.share
    assert (share.matching, share.submitted) == (3, 5)
    assert share.share == pytest.approx(3 / 5)


def test_meta_share_matches_a_partner_pair_exactly():
    pair = ("Thrasios, Triton Hero", "Tymna the Weaver")
    tids = [Tournament("t1", "T1", NOW, None, (
        _deck(pair, "a"), _deck([pair[0]], "b"), _deck([pair[1], pair[0]], "c"),
    ), frozenset())]
    summary = summarize_commanders(_snapshot(*tids), pair, since_days=None)
    assert (summary.share.matching, summary.share.submitted) == (2, 3)


def test_meta_share_is_none_without_submitted_decks_and_says_why():
    summary = summarize_commanders(_snapshot(
        Tournament("t1", "T1", NOW, None, (Standing("x", "id-x", 1, 0, 4, (), None),), frozenset()),
    ), [KINNAN], since_days=None)
    assert summary.share.share is None and summary.share.submitted == 0
    assert summary.share.reason


def test_meta_share_and_summary_follow_the_window_and_size_filters():
    recent = Tournament("t1", "T1", NOW, None, (_deck([KINNAN], "a"), _deck([OTHER], "b")), frozenset())
    old = Tournament("t2", "T2", NOW - 400 * 86_400, None, (_deck([KINNAN], "c"),), frozenset())
    small = Tournament("t3", "T3", NOW, None, (_deck([KINNAN], "d"),), frozenset())
    summary = summarize_commanders(_snapshot(recent, old, small), [KINNAN], since_days=180)
    assert summary.share.submitted == 3 and summary.decks == 2
    filtered = summarize_commanders(_snapshot(recent, old, small), [KINNAN], since_days=None, min_players=2)
    assert filtered.share.submitted == 2 and filtered.decks == 1


def test_commander_summary_to_dict_carries_labels_counts_and_samples():
    tids = [Tournament("t1", "T1", NOW, 4, (
        _deck([KINNAN], "a"), _deck([KINNAN], "b"), _deck([OTHER], "c"),
    ), frozenset())]
    data = summarize_commanders(_snapshot(*tids), [KINNAN], since_days=None).to_dict()
    assert data["commanders"] == [KINNAN]
    assert data["decks"] == 2 and data["games"] == 10
    assert data["win"]["value"] == pytest.approx(0.6)
    assert data["win"]["numerator"] == 6 and data["win"]["denominator"] == 10
    assert data["win"]["players"] == 2
    assert data["conversion"]["value"] is not None
    assert data["meta_share"]["share"] == pytest.approx(2 / 3, abs=1e-3)
    assert data["meta_share"]["matching"] == 2 and data["meta_share"]["submitted"] == 3
    assert data["basis"].startswith("counted")
    assert data["span"] == ["2027-01-15", "2027-01-15"]


def test_the_span_orders_first_and_last_dates():
    newer = Tournament("t1", "T1", NOW, None, (_deck([KINNAN], "a"),), frozenset())
    older = Tournament("t2", "T2", NOW - 40 * 86_400, None, (_deck([KINNAN], "b"),), frozenset())
    data = summarize_commanders(_snapshot(newer, older), [KINNAN], since_days=None).to_dict()
    assert data["span"] == ["2026-12-06", "2027-01-15"]


def test_commander_summary_win_interval_is_present_with_two_players():
    tids = [Tournament("t1", "T1", NOW, None, (
        _deck([KINNAN], "a"), _deck([KINNAN], "b"), _deck([OTHER], "c"),
    ), frozenset())]
    data = summarize_commanders(_snapshot(*tids), [KINNAN], since_days=None).to_dict()
    assert data["win"]["low"] is not None and data["win"]["high"] is not None
