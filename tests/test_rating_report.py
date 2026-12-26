import dataclasses
import json
import urllib.error
from pathlib import Path

import pytest

from cedh_brain.field.associations import builds
from cedh_brain.field.insights import insights
from cedh_brain.field.presentation import TOP_DECK_CREDIT
from cedh_brain.field.rating_report import (
    CARD_CREDIT,
    COMBO_CREDIT,
    RatingReport,
    rating_report,
)
from cedh_brain.snapshot import Snapshot, Standing, Tournament
from tests.helpers_field import KINNAN, entry, field_of
from tests.test_deck_report import small_store

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE = FIXTURES / "field" / "kinnan-sample.jsonl.gz"
PAIRS = FIXTURES / "field" / "pairs-sample.jsonl.gz"
COMBOS = FIXTURES / "spellbook" / "find-my-combos-kinnan-pool.json"
DECK_COMBOS = FIXTURES / "spellbook" / "find-my-combos-kinnan.json"
POOL_SIZE = 200  # a deck lists about a hundred cards; the pool request lists every pool card (471 saved)
NOW = 1_800_000_000
RATED_TEXT = "// Commander\n1 Kinnan, Bonder Prodigy\n// Main\n1 Mana Vault\n1 Sol Ring\n2 Forest\n1 Island\n"
PAIR_TEXT = (
    "// Commander\n1 Thrasios, Triton Hero\n1 Tymna the Weaver\n// Main\n1 Sol Ring\n1 Mana Vault\n2 Forest\n"
)


def combo_fetch(url, headers, body=None):
    assert "commanderspellbook" in url
    return COMBOS.read_bytes() if len(json.loads(body)["main"]) > POOL_SIZE else DECK_COMBOS.read_bytes()


def failing_fetch(url, headers, body=None):
    raise urllib.error.URLError("no combos today")


def report_of(source=RATED_TEXT, snapshot=None, fetch=combo_fetch, tmp_path=None, *, since_days=180, min_players=None):
    snapshot = snapshot or Snapshot(SAMPLE)
    return rating_report(
        source, snapshot, small_store(), tmp_path / "combos", fetch, since_days=since_days, min_players=min_players
    )


@pytest.fixture
def tmp_paths(tmp_path):
    return tmp_path


def test_the_sections_come_in_order_with_their_bases(tmp_paths):
    report = report_of(tmp_path=tmp_paths)
    sections = report.sections()
    assert [title for title, _, _ in sections] == [
        "Field",
        "Composition against the field",
        "Card ratings",
        "Insights",
        "Associations",
        "Combos against the field",
    ]
    assert [basis for _, basis, _ in sections] == ["exact", "counted", "estimate", "estimate", "estimate", "estimate"]
    field_lines = sections[0][2]
    assert any(line.startswith("commander: Kinnan, Bonder Prodigy") for line in field_lines)
    assert any(line.startswith("decks: 289 (exact)") for line in field_lines)
    assert any(line.startswith("window coverage:") and "(exact)" in line for line in field_lines)
    assert any(line.startswith("draw rate:") and "counted" in line for line in field_lines)
    assert any(line.startswith("30-day slices:") for line in field_lines)
    assert any("window:" in line and "days" in line for line in field_lines)
    ratings = "\n".join(sections[2][2])
    assert "top-cut " in ratings


def test_a_pair_deck_report_names_both_commanders_and_uses_only_the_pair_field(tmp_paths):
    report = report_of(source=PAIR_TEXT, snapshot=Snapshot(PAIRS), tmp_path=tmp_paths)
    assert report.commander == "Thrasios, Triton Hero / Tymna the Weaver"
    assert report.field.commanders == ("Thrasios, Triton Hero", "Tymna the Weaver")
    assert len(report.field) == 22
    lines = report.sections()[0][2]
    assert any(line.startswith("commander: Thrasios, Triton Hero / Tymna the Weaver") for line in lines)
    assert any(line.startswith("decks: 22 (exact)") for line in lines)


def test_a_tournament_size_filter_is_printed_beside_the_window(tmp_paths):
    report = report_of(source=PAIR_TEXT, snapshot=Snapshot(PAIRS), tmp_path=tmp_paths, min_players=50)
    lines = report.sections()[0][2]
    window = next(line for line in lines if line.startswith("window:"))
    assert "50+ players" in window and "days" in window
    assert len(report.field) == 16 and report.field.min_players == 50
    assert report.to_dict()["field"]["min_players"] == 50


def test_a_filter_that_removes_every_deck_says_zero_decks_and_shows_no_estimate(tmp_paths):
    report = report_of(source=PAIR_TEXT, snapshot=Snapshot(PAIRS), tmp_path=tmp_paths, min_players=101)
    sections = {title: lines for title, _, lines in report.sections()}
    assert any("0 decks" in line for line in sections["Field"])
    assert any("101+ players" in line for line in sections["Field"])
    for title in ("Card ratings", "Insights", "Associations"):
        assert sections[title] == ["not enough data (0 decks)"]
    assert report.to_dict()["field"]["decks"] == 0


def test_all_time_prints_no_window_length(tmp_paths):
    report = report_of(source=PAIR_TEXT, snapshot=Snapshot(PAIRS), tmp_path=tmp_paths, since_days=None)
    assert report.since_days is None
    assert report.field.window_days is None
    assert any(line.startswith("window:") and "all time" in line for line in report.sections()[0][2])


def test_the_rule_texts_and_credits_are_shown(tmp_paths):
    report = report_of(tmp_path=tmp_paths)
    text = "\n".join(line for _, _, lines in report.sections() for line in lines)
    assert "Strong: shrunk win-rate difference at least +1.00 points" in text
    assert "Popular cards with above-average win rates" in text
    assert "tests run" in text and "passed discovery" in text and "confirmed" in text
    assert "associated with, not caused by" in text
    assert report.credits == (TOP_DECK_CREDIT, COMBO_CREDIT, CARD_CREDIT)


def test_a_failed_combo_request_is_reported_and_the_rest_prints(tmp_paths):
    report = report_of(fetch=failing_fetch, tmp_path=tmp_paths)
    sections = report.sections()
    assert len(sections) == 6
    associations = "\n".join(sections[4][2])
    assert "Combos unavailable: " in associations and "card pairs:" in associations
    assert report.combos is None and report.combos_unavailable
    assert report.credits == (TOP_DECK_CREDIT, CARD_CREDIT)


def twenty_deck_snapshot():
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 0, 3, ("Kinnan, Bonder Prodigy",), (("Forest", None, 99),)) for i in range(20)
    )
    tournament = Tournament("t1", "twenty", NOW, 0, standings, frozenset(), True)
    return Snapshot(Path("unused.jsonl.gz"), [tournament])


def test_a_field_of_twenty_decks_says_no_ratings(tmp_paths):
    report = report_of(snapshot=twenty_deck_snapshot(), fetch=combo_fetch, tmp_path=tmp_paths)
    lines = {title: lines for title, _, lines in report.sections()}
    assert any("no ratings: field too small (20 decks" in line for line in lines["Field"])
    assert lines["Card ratings"] == ["not enough data (20 decks)"]
    assert lines["Insights"] == ["not enough data (20 decks)"]
    assert lines["Associations"] == ["not enough data (20 decks)"]
    assert report.credits == (TOP_DECK_CREDIT, CARD_CREDIT)  # no combo request for a too-small field


def test_to_dict_round_trips_through_json_without_nan(tmp_paths):
    data = report_of(tmp_path=tmp_paths).to_dict()
    text = json.dumps(data, allow_nan=False)
    assert "NaN" not in text and "Infinity" not in text
    loaded = json.loads(text)
    assert loaded["commander"] == "Kinnan, Bonder Prodigy"
    assert loaded["field"]["decks"] == 289
    assert loaded["ratings"] and loaded["insights"]["rules"] and loaded["associations"]["pairs"]
    assert loaded["associations"]["pairs"]["tests_run"] > 0
    assert all(len(str(rating["play_rate"])) <= 8 for rating in loaded["ratings"])


def test_the_closest_build_is_measured_against_the_leader_not_the_defining_cards():
    # 30 decks with A1..A5 (the first 20 also with X1) and 30 with B1..B5. The A build's leader is
    # {A1..A5, X1}; its defining cards are A1..A5 because X1's 0.333 difference is under the 0.5 rule.
    # A deck of {A1, X1} is 2/6 = 0.33 alike to the leader and only 1/5 = 0.20 to the defining cards.
    entries = [entry(i, {"A1", "A2", "A3", "A4", "A5"} | ({"X1"} if i < 20 else set()), 2, 5,
                     player=f"p{i}", tid=f"t{i}") for i in range(30)]
    entries += [entry(30 + i, {"B1", "B2", "B3", "B4", "B5"}, 2, 5, player=f"q{i}", tid=f"t{i}")
                for i in range(30)]  # fmt: skip
    field = field_of(entries)
    build = builds(field)[0]
    report = RatingReport(
        commander=KINNAN, field=field, since_days=180, deck_cards=("A1", "X1"), stats={},
        groups=insights(field, ()), pairs=None, combos=None, builds=(build,), warnings=(),
        combos_unavailable=None, credits=(),
    )  # fmt: skip
    lines = report._association_lines()
    assert any("0.33 alike" in line for line in lines)
    assert not any("0.20 alike" in line for line in lines)


def test_pair_lines_quote_the_real_lift_with_cell_counts(tmp_paths):
    report = report_of(tmp_path=tmp_paths)
    text = "\n".join(report.sections()[4][2])
    rows = [row for row in report.pairs.details if row.half == "confirmation"] or report.pairs.details
    assert rows
    row = next(row for row in rows if f"{row.a} + {row.b}" in text)
    assert f"lift {row.lift:.2f}" in text  # the observed-over-expected lift, not exp(log odds)
    assert f"{row.both} decks with both, {row.only_a} only {row.a}, {row.only_b} only {row.b}" in text
    # the lines are ordered by the real lift, not by the log-odds estimate
    detail = {(item.a + " + " + item.b): item for item in report.pairs.details if item.half == "confirmation"}
    deck = set(report.deck_cards)
    relevant = [f.label for f in report.pairs.findings if deck & set(f.label.split(" + ")) and f.label in detail]
    ordered = [line.strip().split(": ")[0] for line in text.splitlines() if " lift " in line]
    assert ordered == sorted(relevant, key=lambda label: -detail[label].lift)[: len(ordered)]


def test_to_dict_pair_entries_carry_log_odds_lift_and_cells(tmp_paths):
    pairs = report_of(tmp_path=tmp_paths).to_dict()["associations"]["pairs"]
    assert pairs["findings"]
    finding = pairs["findings"][0]
    for key in ("log_odds", "interval_on_lift", "lift", "both", "only_first", "only_second", "field_size"):
        assert key in finding
    assert finding["log_odds"] == finding["estimate"]
    assert finding["lift"] is not None and finding["lift"] > 0
    assert finding["both"] is not None and finding["only_first"] is not None


def test_an_internal_error_in_card_pairs_is_not_swallowed(monkeypatch, tmp_paths):
    import cedh_brain.field.rating_report as module

    def broken(field):
        raise ValueError("bug in the pair code")

    monkeypatch.setattr(module, "card_pairs", broken)
    with pytest.raises(ValueError, match="bug in the pair code"):
        report_of(tmp_path=tmp_paths)


def test_a_bare_value_error_from_the_combo_fetcher_is_not_swallowed(tmp_paths):
    # UnexpectedComboResponse subclasses ValueError, so only that subclass may be caught; a plain ValueError is a bug
    def fetch(url, headers, body=None):
        raise ValueError("bug in a fetcher")

    with pytest.raises(ValueError, match="bug in a fetcher"):
        report_of(fetch=fetch, tmp_path=tmp_paths)


def test_a_collapsed_top_cut_difference_says_so_instead_of_a_single_number():
    from cedh_brain.field.rating_report import _cut_phrase
    from cedh_brain.field.ratings import CardStat
    from cedh_brain.field.shrinkage import Shrunk

    collapsed = Shrunk(0.0, 0.02, 0.05, 0.05, 0.05, 0.0, 0.0, "no spread beyond sampling noise (tau2 = 0)")
    stat = CardStat("X", 50, 50, 0.5, 0, 0, None, None, None, None, None, collapsed, "Average", ())
    phrase = _cut_phrase(stat)
    assert phrase == "top-cut difference not available (no spread beyond sampling noise (tau2 = 0))"
    assert "0.05 points" not in phrase


def test_build_lines_print_rates_ranges_games_and_the_note():
    # one build of 30 A-decks and 30 B-decks; the deck's A1 is closer to Build 1, but B1 to Build 2
    entries = [entry(i, {"A1", "A2", "A3", "A4", "A5", "Staple"}, 2, 5, cut=i % 2 == 0, player=f"p{i}")
               for i in range(30)]
    entries += [entry(30 + i, {"B1", "B2", "B3", "B4", "B5", "Staple"}, 3, 5, cut=i % 2 == 0, player=f"q{i}")
                for i in range(30)]
    field = field_of(entries)
    report = RatingReport(
        commander=KINNAN, field=field, since_days=180, deck_cards=("B1", "B2", "B3", "Staple"), stats={},
        groups=insights(field, ()), pairs=None, combos=None, builds=builds(field), warnings=(),
        combos_unavailable=None, credits=(),
    )
    lines = "\n".join(report._association_lines())
    assert "Build 1:" in lines and "Build 2:" in lines
    assert "win rate " in lines and "likely " in lines and " conversion " in lines
    assert "150 games" in lines and "30 cut entries" in lines
    assert "not a named archetype" in lines
    build_lines = [line for line in lines.splitlines() if line.startswith("  Build ")]
    assert len(build_lines) == 2
    assert "<- closest to this deck (0.60 alike)" in build_lines[1]
    assert "closest" not in build_lines[0]
    # Staple is in every deck, so it is a staple: it is in no build's set and cannot raise the similarity
    assert all("Staple" not in build.leader_cards for build in builds(field))
    assert "0.75 alike" not in lines


def test_to_dict_has_warnings_closest_build_leader_cards_and_combo_details(tmp_paths):
    data = report_of(tmp_path=tmp_paths).to_dict()
    assert isinstance(data["warnings"], list)
    builds_data = data["associations"]["builds"]
    assert builds_data and all("leader_cards" in build for build in builds_data)
    assert data["associations"]["closest_build"] in [build["label"] for build in builds_data]
    assert data["field"]["field_too_small"] is False
    # combo entries are pinned with a constructed confirmed combo in
    # test_combo_dict_entries_carry_decks_running_and_deck_runs_it; the real sample confirms none


def test_a_measurable_top_cut_difference_prints_its_numbers():
    from cedh_brain.field.rating_report import _cut_phrase
    from cedh_brain.field.ratings import CardStat
    from cedh_brain.field.shrinkage import Shrunk

    measured = Shrunk(-0.02, 0.01, -0.02, -0.0396, -0.0004, 0.0, 0.5)
    stat = CardStat("X", 50, 50, 0.5, 0, 0, None, None, None, None, None, measured, "Average", ())
    assert _cut_phrase(stat) == "top-cut -2.00 points (likely -3.96 to -0.04)"


def test_no_build_resembles_a_deck_that_matches_nothing():
    entries = [entry(i, {"A1", "A2", "A3", "A4", "A5"}, 2, 5, player=f"p{i}") for i in range(30)]
    entries += [entry(30 + i, {"B1", "B2", "B3", "B4", "B5"}, 2, 5, player=f"q{i}") for i in range(30)]
    field = field_of(entries)
    report = RatingReport(
        commander=KINNAN, field=field, since_days=180, deck_cards=("Z1", "Z2"), stats={},
        groups=insights(field, ()), pairs=None, combos=None, builds=builds(field), warnings=(),
        combos_unavailable=None, credits=(),
    )
    lines = report._association_lines()
    assert "no build resembles this deck" in "\n".join(lines)


def test_combo_dict_entries_carry_decks_running_and_deck_runs_it():
    from cedh_brain.field.associations import ComboAssociation
    from cedh_brain.field.rating_report import _combo_family_dict
    from cedh_brain.field.safeguards import FamilyResult, Finding

    field = field_of([entry(i, {"A", "B"} if i < 60 else {"C"}, 2, 5, player=f"p{i}") for i in range(100)])
    finding = Finding("win: z: A + B", 0.1, (0.05, 0.2), 0.001, 0.01, True, True, 60, 60)
    detail = ComboAssociation("z", ("A", "B"), 60, 0.6)
    result = FamilyResult("combo win rate / combo top cut", 2, 1, 1, (finding,), (), (), details=(detail,))
    for deck_cards, expected in ((("A", "B"), True), (("A",), False)):
        report = RatingReport(
            commander=KINNAN, field=field, since_days=180, deck_cards=deck_cards, stats={},
            groups=insights(field, ()), pairs=None, combos=result, builds=(), warnings=(),
            combos_unavailable=None, credits=(),
        )  # fmt: skip
        row = _combo_family_dict(report)["findings"][0]
        assert row["decks_running"] == 60 and row["deck_runs_it"] is expected
        assert row["share_of_field"] == pytest.approx(0.6)


def test_report_percentages_are_cut_toward_zero_like_the_insight_groups():
    from cedh_brain.field.insights import percent

    assert percent(0.2496) == "24.9%"  # never shows the 25.0% threshold it has not reached
    assert percent(0.25) == "25.0%"


# ---- pins for the mutation gate


def field_with(deck_count, *, draws=0, cut_every=2):
    return field_of([
        dataclasses.replace(entry(i, {"X"}, 2, 5, cut=i % cut_every == 0, player=f"p{i}"), draws=draws)
        for i in range(deck_count)
    ])  # fmt: skip


def report_with(field, deck_cards=(), pairs=None, combos=None, builds=(), groups=None):
    return RatingReport(
        commander=KINNAN, field=field, since_days=180, deck_cards=tuple(deck_cards), stats={},
        groups=groups or insights(field, ()), pairs=pairs, combos=combos, builds=builds, warnings=(),
        combos_unavailable=None, credits=(),
    )  # fmt: skip


def test_the_field_lines_count_games_and_known_cuts_exactly():
    report = report_with(field_with(30, draws=1))
    lines = "\n".join(report._field_lines())
    assert "decks: 30 (exact)" in lines
    assert "decks with a known cut: 30 (exact)" in lines  # every entry has a cut outcome (False is known)
    assert "players: 30 (exact)" in lines
    assert "games: 180 (exact)" in lines  # 30 decks x (2 wins + 1 draw + 3 losses)
    assert "no ratings: field too small" not in lines and "weak below 100 decks" in lines


def test_thirty_decks_is_exactly_enough_for_the_later_sections():
    report = report_with(field_with(30))
    sections = {title: lines for title, _, lines in report.sections()}
    assert sections["Card ratings"] != ["not enough data (30 decks)"]
    assert sections["Insights"] != ["not enough data (30 decks)"]
    assert sections["Associations"] != ["not enough data (30 decks)"]
    data = report.to_dict()
    assert data["field"]["too_small"] is False and data["field"]["field_too_small"] is False


def test_a_hundred_decks_is_exactly_enough_to_drop_the_weak_warning():
    report = report_with(field_with(100))
    lines = "\n".join(report._field_lines())
    assert "weak below" not in lines
    data = report.to_dict()
    assert data["field"]["field_warning"] is None and data["field"]["too_small"] is False


def fake_pairs(count):
    from cedh_brain.field.associations import PairAssociation
    from cedh_brain.field.safeguards import FamilyResult, Finding

    findings, details = [], []
    for i in range(count):
        findings.append(Finding(f"X + P{i}", 1.0 + i / 10, (1.0, 2.0), 0.001, 0.01, True, True, 50, 50))
        details.append(PairAssociation("X", f"P{i}", 10, 5, 5, 80, 1.0 + i / 10, 0.1, float(i + 1), "confirmation"))
    return FamilyResult("card pairs", count, count, count, tuple(findings), (), (), details=tuple(details))


def test_the_pair_list_stops_at_ten_and_says_how_many_more():
    eleven = report_with(field_with(30), ("X",), pairs=fake_pairs(11))
    lines = eleven._association_lines()
    assert sum(" lift " in line for line in lines) == 10
    assert "  and 1 more" in lines
    ten = report_with(field_with(30), ("X",), pairs=fake_pairs(10))
    assert not any("more" in line for line in ten._association_lines())


def test_the_combo_line_names_its_statistic_and_sample_and_whether_the_deck_runs_it():
    from cedh_brain.field.associations import ComboAssociation
    from cedh_brain.field.safeguards import FamilyResult, Finding

    finding = Finding("win: z: A + B", 0.1, (0.05, 0.2), 0.001, 0.01, True, True, 60, 60)
    detail = ComboAssociation("z", ("A", "B"), 60, 0.6)
    combos = FamilyResult("combo win rate / combo top cut", 2, 1, 1, (finding,), (), (), details=(detail,))
    lines = report_with(field_with(30), ("A", "B"), combos=combos)._combo_lines()
    assert lines == ["  A + B: win rate +0.100 (estimate, 60 decks) - this deck runs it"]
    missing = report_with(field_with(30), ("A",), combos=combos)._combo_lines()
    assert "this deck does not run it" in missing[0]
    # a deck exactly equal to the pieces (the commander included) still runs it
    equal = ComboAssociation("z", ("A", KINNAN), 60, 0.6)
    commander_finding = Finding("win: z: A + Kinnan, Bonder Prodigy", 0.1, (0.0, 0.2), 0, 0.01, True, True, 60, 60)
    equal_combos = FamilyResult("combo", 2, 1, 1, (commander_finding,), (), (), details=(equal,))
    assert "this deck runs it" in report_with(field_with(30), ("A",), combos=equal_combos)._combo_lines()[0]


def test_build_lines_show_the_defining_cards_not_a_placeholder():
    entries = [entry(i, {"A1", "A2", "A3", "A4", "A5"}, 2, 5, player=f"p{i}") for i in range(30)]
    entries += [entry(30 + i, {"B1", "B2", "B3", "B4", "B5"}, 2, 5, player=f"q{i}") for i in range(30)]
    field = field_of(entries)
    lines = "\n".join(report_with(field, ("B1",), builds=builds(field))._association_lines())
    assert "non-staple cards: A1, A2, A3, A4, A5" in lines
    assert "no defining cards" not in lines


def test_rate_and_pair_line_formatting_order_the_interval_low_to_high():
    from cedh_brain.field.rating_report import _pair_line, _rate
    from cedh_brain.field.safeguards import Finding

    assert _rate(0.25, (0.1, 0.4), 10, "games") == "25.0% (likely 10.0% to 40.0%), 10 games"
    assert _rate(None, None, 10, "games") == "n/a (10 games)"
    finding = Finding("A + B", 1.0, (1.5, 2.5), 0.1, 0.2, True, True, 10, 10)
    assert "1.50 to 2.50 on the lift scale" in _pair_line(finding, None)


def test_finding_dict_keeps_the_interval_bounds_in_order():
    from cedh_brain.field.rating_report import _finding_dict
    from cedh_brain.field.safeguards import Finding

    entry = _finding_dict(Finding("A", 1.0, (0.004, 0.008), 0.1, 0.2, True, True, 10, 10))
    assert entry["interval"] == [0.004, 0.008]


def test_the_family_dicts_are_none_without_a_family():
    from cedh_brain.field.rating_report import _combo_family_dict, _pair_family_dict

    report = report_with(field_with(30))
    assert _pair_family_dict(report) is None and _combo_family_dict(report) is None


def test_the_combo_dict_marks_a_deck_that_exactly_holds_the_pieces():
    from cedh_brain.field.associations import ComboAssociation
    from cedh_brain.field.rating_report import _combo_family_dict
    from cedh_brain.field.safeguards import FamilyResult, Finding

    finding = Finding("win: z: A + Kinnan, Bonder Prodigy", 0.1, (0.0, 0.2), 0, 0.01, True, True, 60, 60)
    detail = ComboAssociation("z", ("A", KINNAN), 60, 0.6)
    combos = FamilyResult("combo", 2, 1, 1, (finding,), (), (), details=(detail,))
    report = report_with(field_with(30), ("A",), combos=combos)
    assert _combo_family_dict(report)["findings"][0]["deck_runs_it"] is True


def test_the_dict_counts_known_cuts_and_games_exactly():
    data = report_with(field_with(30, draws=1)).to_dict()
    assert data["field"]["decks_with_known_cut"] == 30
    assert data["field"]["games"] == 180


def test_refresh_combos_defaults_to_false_and_reuses_the_cache(tmp_paths):
    calls = []

    def fetch(url, headers, body=None):
        calls.append(1)
        return COMBOS.read_bytes()

    report_of(fetch=fetch, tmp_path=tmp_paths)
    first = len(calls)
    report_of(fetch=fetch, tmp_path=tmp_paths)
    assert first == 2 and len(calls) == first  # the deck's request and the field's pool request, then none


def test_a_thirty_deck_field_still_runs_the_association_families(tmp_paths):
    standings = tuple(
        Standing(f"p{i}", f"p{i}", 2, 0, 3, ("Kinnan, Bonder Prodigy",), (("X", None, 99),)) for i in range(30)
    )
    snapshot = Snapshot(Path("unused.jsonl.gz"), [Tournament("t1", "thirty", NOW, 0, standings, frozenset(), True)])
    report = rating_report(RATED_TEXT, snapshot, small_store(), tmp_paths / "combos", combo_fetch)
    assert report.pairs is not None and report.builds


def test_a_rating_report_does_not_refresh_a_warm_combo_cache(tmp_paths):
    import json as json_module
    from cedh_brain.combos import find_combos
    from cedh_brain.field.rating_report import rating_report_of
    from cedh_brain.importers.text import parse_decklist

    small_requests = []

    def counting_fetch(url, headers, body=None):
        if len(json_module.loads(body)["main"]) > POOL_SIZE:
            return COMBOS.read_bytes()  # the pool's own request is allowed
        small_requests.append(url)
        return DECK_COMBOS.read_bytes()

    deck = parse_decklist(RATED_TEXT)
    find_combos(deck, tmp_paths / "combos", combo_fetch, refresh=True)
    report = rating_report_of(deck, Snapshot(SAMPLE), small_store(), tmp_paths / "combos", counting_fetch)
    assert report.combos is not None
    assert small_requests == [], "the deck's own combos come from the cache, not the network"


# --- the dashboard's deck rating and cards-analysed figures ---

from cedh_brain.field.rating_report import deck_rating_summary


def test_deck_rating_summary_picks_the_word_most_rated_cards_hold():
    summary = deck_rating_summary({"A": "Strong", "B": "Strong", "C": "Average", "D": "Sub-optimal"})
    assert summary["rating"] == "Strong"
    assert summary["shares"]["Strong"] == pytest.approx(0.5)
    assert summary["shares"]["Average"] == pytest.approx(0.25)
    assert summary["shares"]["Sub-optimal"] == pytest.approx(0.25)
    assert summary["rated"] == 4 and summary["rated_of"] == 4
    assert "composite" in summary["rule"] or "derived" in summary["rule"]


def test_a_tie_goes_to_the_more_cautious_word():
    assert deck_rating_summary({"A": "Strong", "B": "Average"})["rating"] == "Average"
    assert deck_rating_summary({"A": "Average", "B": "Sub-optimal"})["rating"] == "Sub-optimal"


def test_unrated_cards_are_counted_but_never_change_the_word():
    summary = deck_rating_summary({"A": "Strong", "B": "Not enough data", "C": "Not enough data"})
    assert summary["rating"] == "Strong" and summary["shares"]["Strong"] == 1.0
    assert summary["rated"] == 1 and summary["rated_of"] == 3


def test_no_rated_card_is_none_with_a_reason_never_a_zero():
    summary = deck_rating_summary({"A": "Not enough data"})
    assert summary["rating"] is None and summary["reason"]
    assert summary["rated"] == 0 and summary["rated_of"] == 1
    assert all(share is None for share in summary["shares"].values())


def test_the_rating_report_carries_the_dashboard_figures(tmp_paths):
    report = report_of(tmp_path=tmp_paths)
    data = report.to_dict()
    assert data["cards_analysed"]["total"] == len(report.nonland_cards)
    assert data["cards_analysed"]["analysed"] <= data["cards_analysed"]["total"]
    assert data["cards_analysed"]["scope"] == "nonland cards"
    assert data["deck_rating"]["rated"] <= data["cards_analysed"]["analysed"]
    words = {row["rating"] for row in data["ratings"]}
    if data["deck_rating"]["rating"] is not None:
        assert data["deck_rating"]["rating"] in words
        assert data["deck_rating"]["shares"][data["deck_rating"]["rating"]] == max(
            share for share in data["deck_rating"]["shares"].values()
        )
