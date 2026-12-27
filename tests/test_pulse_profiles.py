"""PR 1: archive commander histories, pair collapse, optional saved versions."""
from __future__ import annotations

import pytest

from cedh_brain.config import tournament_db_path
from cedh_brain.pulse.keys import commander_key, keys_match
from cedh_brain.pulse.legality import post_change_coverage
from cedh_brain.pulse.lists import inclusion, iter_registrations
from cedh_brain.pulse.profiles import build_profile
from cedh_brain.pulse.seed import ARCHIVE_SEED, archive_coverage, rank_commanders, seed_share
from cedh_brain.pulse.variants import cluster_variants
from cedh_brain.pulse.versions import compare_saved_versions, compare_version, preview_substitution
from cedh_brain.pulse.watchlist import Watchlist, load_watchlist, save_watchlist, watchlist_path
from cedh_brain.pulse.windows import ARCHIVE_RECENT, ROGSI_YEAR, Window, snapshot_as_of
from cedh_brain.snapshot import Snapshot
from cedh_brain.store.decks import DeckStore
from tests.pulse_support import KINNAN, complete_cards, kinnan_deck, snapshot_of, standing, tournament


@pytest.fixture(scope="session")
def archive_snapshot():
    return Snapshot(tournament_db_path())


def test_five_baselines_from_the_archive_with_zero_decks_and_chat_off(archive_snapshot):
    coverage = archive_coverage(archive_snapshot)
    assert coverage == {
        "events": 329,
        "standings": 16123,
        "named": 12353,
        "complete_named": 12346,
        "unnamed": 3770,
    }
    rows = rank_commanders(archive_snapshot)
    assert [row.commander_key for row in rows] == list(ARCHIVE_SEED)
    assert [(row.named, row.complete, row.pilots_with_lists) for row in rows] == [
        (1204, 1202, 719),
        (991, 990, 651),
        (703, 703, 414),
        (668, 668, 459),
        (613, 613, 421),
    ]
    watched, named = seed_share(archive_snapshot)
    assert (watched, named) == (4179, 12353)
    watches = Watchlist.seed(archive_snapshot)
    assert len(watches.active()) == 5
    profile = build_profile(archive_snapshot, ARCHIVE_SEED[1])
    assert profile.chat == "off"
    assert profile.coverage["results"] == "archive"


def test_kinnan_rok_tahk_inclusion_and_pair_collapse(archive_snapshot):
    profile = build_profile(archive_snapshot, "Kinnan, Bonder Prodigy")
    movement = profile.movement
    assert movement["previous"] == {"lists": 13, "of": 310, "rate": 13 / 310}
    assert movement["recent"]["lists"] == 71 and movement["recent"]["of"] == 328
    assert round(movement["delta_pp"], 1) == 17.5
    recent = iter_registrations(
        archive_snapshot,
        "Kinnan, Bonder Prodigy",
        window=Window(*ARCHIVE_RECENT),
        min_players=32,
        complete_only=True,
    )
    holding = [row for row in recent if "Rok-Tahk, Budding Scientist" in row.cards]
    assert len(holding) == 71
    assert len({row.player_id for row in holding if row.player_id}) == 61
    assert len({row.tid for row in holding}) == 42
    assert profile.pairs["list_pair_matches"] == 3
    assert profile.pairs["distinct_pairs"] == 1
    assert profile.pairs["with_basalt"] == {"lists": 12, "of": 71}
    assert profile.pairs["without_basalt"] == {"lists": 172, "of": 257}
    assert profile.pairs["with_bellower"] == {"lists": 61, "of": 71}
    assert profile.variants
    assert movement["variants"]
    assert any("variants" in item for item in profile.unresolved)
    assert profile.opponents and profile.opponents[0]["section"] == "what you may face"


def test_investigated_inclusions_match_the_plan(archive_snapshot):
    expected = {
        "Kraum, Ludevic's Opus / Tymna the Weaver": ((71, 377), (124, 437)),
        "Rograkh, Son of Rohgahh / Thrasios, Triton Hero": ((91, 234), (105, 222)),
        "Sisay, Weatherlight Captain": ((116, 221), (133, 219)),
        "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept": ((15, 198), (58, 210)),
    }
    for key, (previous, recent) in expected.items():
        profile = build_profile(archive_snapshot, key)
        assert (profile.movement["previous"]["lists"], profile.movement["previous"]["of"]) == previous
        assert (profile.movement["recent"]["lists"], profile.movement["recent"]["of"]) == recent


def test_rogsi_polymorph_and_griselbrand_have_no_post_change_coverage(archive_snapshot):
    profile = build_profile(archive_snapshot, "Silas Renn, Seeker Adept / Rograkh, Son of Rohgahh")
    year = iter_registrations(
        archive_snapshot,
        "Rograkh, Son of Rohgahh / Silas Renn, Seeker Adept",
        window=Window(*ROGSI_YEAR, left_open=False),
        complete_only=True,
    )
    assert inclusion(year, "Polymorph") == (10, 4249)
    assert profile.legality["status"] == "no eligible post-change coverage"
    assert profile.legality["polymorph_year"]["lists"] == 10
    assert profile.legality["polymorph_year"]["of"] == 4249
    assert profile.legality["polymorph_year"]["pilots"] == 6
    assert profile.legality["polymorph_year"]["with_broodlord"] == 8
    verdict = post_change_coverage(
        year, "Griselbrand", effective_at=profile.legality["effective_at"], latest_event=archive_snapshot.span()[1]
    )
    assert verdict.message == "no eligible post-change coverage"


def test_reversed_partners_match_and_watchlist_is_editable(archive_snapshot, tmp_path):
    assert keys_match("Tymna the Weaver / Kraum, Ludevic's Opus", "Kraum, Ludevic's Opus / Tymna the Weaver")
    assert commander_key(["Silas Renn, Seeker Adept", "Rograkh, Son of Rohgahh"]) == ARCHIVE_SEED[-1]
    watches = Watchlist.seed(archive_snapshot)
    watches.add("Tayam, Luminous Enigma")
    watches.pause("Kinnan, Bonder Prodigy")
    watches.pin(ARCHIVE_SEED[0])
    watches.update(ARCHIVE_SEED[0], top_n=8, min_players=16)
    watches.remove("Sisay, Weatherlight Captain")
    keys = {watch.commander_key for watch in watches.all()}
    assert "Tayam, Luminous Enigma" in keys
    assert "Sisay, Weatherlight Captain" not in keys
    assert watches.get("Kinnan, Bonder Prodigy").paused is True
    watches.apply_monthly_ranking(archive_snapshot)
    assert watches.get("Kinnan, Bonder Prodigy").paused is True
    assert watches.get(ARCHIVE_SEED[0]).top_n == 8
    path = watchlist_path(tmp_path)
    save_watchlist(watches, path)
    loaded = load_watchlist(path)
    assert loaded.get("Kinnan, Bonder Prodigy").paused is True
    assert loaded.get(ARCHIVE_SEED[0]).min_players == 16
    assert loaded.get("Sisay, Weatherlight Captain") is None


def test_two_saved_versions_show_different_gaps_and_history_survives_deck_changes(tmp_path):
    start = 1_790_000_000
    events = []
    for event in range(5):
        rows = []
        for i in range(4):
            cards = complete_cards("Sol Ring", "Mana Vault", "Basalt Monolith", "Woodland Bellower")
            rows.append(standing(f"p{event}-{i}", KINNAN, cards, player_id=f"p{event}-{i}"))
        events.append(tournament(f"e{event}", start + event, rows, size=32))
    snap = snapshot_of(tmp_path / "s.jsonl.gz", events)
    field = iter_registrations(snap, KINNAN, complete_only=True)
    first = kinnan_deck(("Sol Ring", "Mana Vault", "Basalt Monolith"))
    second = kinnan_deck(("Sol Ring", "Mana Vault", "Woodland Bellower"))
    report_a = compare_version(first, field, deck_id="d1", version=1)
    report_b = compare_version(second, field, deck_id="d1", version=2)
    assert "Woodland Bellower" in report_a.missing_core
    assert "Basalt Monolith" in report_b.missing_core
    assert report_a.gaps != report_b.gaps
    store = DeckStore(tmp_path / "decks")
    created = store.create("Kinnan test", first)
    store.save_version(created.deck_id, second, note="swap basalt for bellower", base_version=1)
    watches = Watchlist()
    watches.add("Kinnan, Bonder Prodigy")
    watches.follow_version("Kinnan, Bonder Prodigy", created.deck_id, 1)
    watches.follow_version("Kinnan, Bonder Prodigy", created.deck_id, 2)
    pinned = compare_saved_versions(store, watches.pins("Kinnan, Bonder Prodigy"), field)
    assert len(pinned) == 2
    assert pinned[0].gaps != pinned[1].gaps
    history_before = build_profile(snap, KINNAN, min_players=1)
    store.delete(created.deck_id, confirm_id=created.deck_id)
    watches.drop_deck(created.deck_id)
    history_after = build_profile(snap, KINNAN, min_players=1)
    assert history_before.complete == history_after.complete
    assert history_before.named == history_after.named
    assert watches.get("Kinnan, Bonder Prodigy") is not None
    assert watches.pins() == ()
    preview = preview_substitution(first, "Basalt Monolith", "Rok-Tahk, Budding Scientist")
    assert preview["saved"] is False and preview["ok"] is True


def test_unnamed_entries_are_not_classified(tmp_path):
    named = standing("a", KINNAN, complete_cards("Sol Ring"), player_id="a")
    unnamed = standing("b", (), complete_cards("Sol Ring"), player_id="b")
    snap = snapshot_of(tmp_path / "s.jsonl.gz", [tournament("e1", 1_790_000_000, [named, unnamed])])
    rows = iter_registrations(snap, named_only=True)
    assert all(row.commanders for row in rows)
    assert len(rows) == 1
    assert rows[0].commanders == KINNAN
    assert iter_registrations(snap, KINNAN, named_only=True) == rows


def test_small_variant_clusters_are_kept_and_later_events_stay_out_of_an_earlier_cutoff(tmp_path):
    early = 1_790_000_000
    late = early + 10_000
    early_rows = [standing(f"a{i}", KINNAN, complete_cards("Sol Ring", "Mana Vault"), player_id=f"a{i}") for i in range(3)]
    late_rows = [standing(f"b{i}", KINNAN, complete_cards("Sol Ring", "Rhystic Study"), player_id=f"b{i}") for i in range(3)]
    snap = snapshot_of(
        tmp_path / "s.jsonl.gz",
        [tournament("early", early, early_rows, size=32), tournament("late", late, late_rows, size=32)],
    )
    field = iter_registrations(snap, KINNAN, complete_only=True)
    variants = cluster_variants(field)
    assert len(variants) >= 2
    assert all(variant.label != "other" for variant in variants)
    earlier = snapshot_as_of(snap, early)
    profile = build_profile(earlier, KINNAN, as_of=early, min_players=1)
    assert profile.complete == 3
    assert profile.as_of == early
