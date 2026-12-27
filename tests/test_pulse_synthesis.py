"""PR 7: claim synthesis, field checks, corrections and immediate revocation."""
from __future__ import annotations

import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider
from cedh_brain.pulse.movement import card_movement
from cedh_brain.pulse.synthesis import (
    FieldContext,
    apply_correction,
    attention_score,
    core_report,
    public_facts,
    replay_batches,
    replay_responder,
    revoke_scope,
    surviving_claims,
)
from cedh_brain.snapshot import Snapshot
from tests.pulse_support import complete_cards, snapshot_of, standing, tournament

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "pr7" / "m1-m6.json"
BATCH1 = datetime(2026, 12, 18, 18, 0, tzinfo=UTC)
ORACLE = {
    "Kinnan, Bonder Prodigy": "{T}: Add mana. {5}{G}{U}: Look at the top five cards of your library.",
    "Basalt Monolith": "{T}: Add {C}{C}{C}. {3}: Untap Basalt Monolith.",
    "Thran Dynamo": "{T}: Add {C}{C}{C}.",
}


def _unix(when: datetime) -> int:
    return int(when.timestamp())


def _kinnan_list(marker: str, *cards: str):
    named = [("Basalt Monolith", 1)] if "Basalt Monolith" in cards else []
    extras = [(card, 1) for card in cards if card != "Basalt Monolith"]
    extras.append((marker, 1))
    packed = named + extras
    return complete_cards(*[name for name, _count in packed])


def field_snapshot(path: Path, cutoff: datetime) -> Snapshot:
    previous_end = cutoff - timedelta(days=28)
    recent_end = cutoff
    events = []
    for window_name, end, basalt_lists in (("prev", previous_end, 60), ("recent", recent_end, 68)):
        per_event = basalt_lists // 4
        extra = basalt_lists % 4
        remaining = basalt_lists
        without = 100 - basalt_lists
        index = 0
        for event_no in range(4):
            started = end - timedelta(days=7 - event_no)
            rows = []
            event_basalt = per_event + (1 if event_no < extra else 0)
            for slot in range(25):
                index += 1
                use_basalt = slot < event_basalt
                if use_basalt:
                    remaining -= 1
                    cards = _kinnan_list(f"Marker {window_name}-{index}", "Basalt Monolith", "Thran Dynamo")
                else:
                    without -= 1
                    cards = _kinnan_list(f"Marker {window_name}-{index}", "Thran Dynamo")
                rows.append(
                    standing(
                        f"{window_name}-{event_no}-{slot}",
                        ("Kinnan, Bonder Prodigy",),
                        cards,
                        player_id=f"{window_name}-{event_no}-{slot}",
                    )
                )
            events.append(tournament(f"{window_name}-{event_no}", _unix(started), rows, size=32))
        assert remaining == 0
        assert without == 0
    return snapshot_of(path, events)


def field_context(path: Path, as_of: datetime, *, banned=()) -> FieldContext:
    return FieldContext(
        snapshot=field_snapshot(path, as_of),
        commander_key="Kinnan, Bonder Prodigy",
        as_of_unix=_unix(as_of),
        banned=frozenset(banned),
        oracle=ORACLE,
        card_names={"oid-basalt": "Basalt Monolith", "oid-dynamo": "Thran Dynamo"},
    )


def import_until(corpus: Corpus, as_of: datetime) -> None:
    import json

    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload["as_of"] = as_of.isoformat().replace("+00:00", "Z")
    payload["messages"] = [message for message in payload["messages"] if datetime.fromisoformat(message["sent_at"].replace("Z", "+00:00")) <= as_of]
    corpus.import_fixture(payload)


def extract(corpus: Corpus, as_of: datetime):
    extractor = Extractor(corpus, FakeGrokProvider(replay_responder))
    return extractor.run(as_of=as_of), extractor


def swap_topic(report):
    topics = [topic for topic in report.topics if topic.origins]
    assert topics
    return max(topics, key=lambda topic: topic.attention)


def test_attention_formula_matches_the_worked_replay():
    assert attention_score(origins=1, specific=True, recent=True, field_change=False) == 4
    assert attention_score(origins=2, specific=True, recent=True, field_change=False) == 6
    assert attention_score(origins=2, specific=True, recent=True, field_change=True) == 8


def test_replay_m1_to_m6_scores_4_6_8_then_withdrawn_with_public_facts_intact(tmp_path):
    corpus = Corpus(tmp_path / "pulse.duckdb")
    scores = []
    public_before = None
    for batch in replay_batches():
        as_of = batch["as_of"]
        if batch["name"] == "revoke":
            revoke_scope(corpus, "s1-brew", as_of=as_of, field_ctx=field_context(tmp_path / "field.duckdb", BATCH1 + timedelta(hours=96)))
            report = core_report(corpus, field_context(tmp_path / "field.duckdb", BATCH1 + timedelta(hours=96)), as_of=as_of)
            assert report.withdrawn or report.chat == "withdrawn" or report.attention is None
            assert report.citations == ()
            public_after = public_facts(field_context(tmp_path / "field.duckdb", BATCH1 + timedelta(hours=96)))
            assert public_before is not None
            assert public_after.cards == public_before.cards
            assert any("Basalt inclusion +8 pp" in note for note in public_after.notes)
            scores.append("withdrawn")
            continue
        if batch["name"] == "next-batch":
            report = core_report(corpus, field_context(tmp_path / "field.duckdb", BATCH1 + timedelta(hours=96)), as_of=as_of)
            assert report.attention is None
            assert report.citations == ()
            scores.append("withdrawn")
            continue
        import_until(corpus, as_of)
        extraction, _extractor = extract(corpus, as_of)
        field = field_context(tmp_path / "field.duckdb", as_of) if batch["hours"] >= 96 else FieldContext(oracle=ORACLE)
        if batch["hours"] >= 96:
            field = field_context(tmp_path / "field.duckdb", as_of)
        report = core_report(corpus, field, as_of=as_of, extraction=extraction)
        topic = swap_topic(report)
        scores.append(topic.attention)
        if batch["hours"] == 0:
            cited = {citation.message_id for claim in topic.claims for citation in claim.citations}
            assert cited >= {"M1", "M2", "M3"}
            assert topic.origins == 1
            assert topic.games_by_origin == ((topic.claims[0].origin_group, 6),) or any(games == 6 for _origin, games in topic.games_by_origin)
            assert topic.attention == 4
            assert topic.discussion == "tested"
        if batch["hours"] == 48:
            cited = {citation.message_id for topic in report.topics for claim in topic.claims for citation in claim.citations}
            assert cited >= {"M1", "M2", "M3", "M4", "M5", "M6"}
            assert topic.origins == 2
            assert topic.discussion == "contested"
            assert topic.attention == 6
            assert any(claim.proposition_type == "question" for topic in report.topics for claim in topic.claims)
            assert any(claim.proposition_type == "rules assertion" for topic in report.topics for claim in topic.claims)
            games = [games for _origin, games in topic.games_by_origin]
            assert 6 in games and 5 in games
            assert 11 not in games
            assert any("not pooled" in caveat for caveat in topic.caveats)
            assert any(check.reason == "colorless alone cannot pay the colored pips" for topic in report.topics for check in topic.checks)
        if batch["hours"] == 96:
            assert topic.attention == 8
            assert topic.field_change is True
            assert topic.alert is True
            public_before = report.public
            basalt = next(card for card in report.public.cards if card["card"] == "Basalt Monolith")
            assert basalt["previous"] == {"lists": 60, "of": 100}
            assert basalt["recent"] == {"lists": 68, "of": 100}
            assert basalt["delta_pp"] == 8.0
            assert any("No eligible cut data" in note for note in report.public.notes)
            assert any("did not" in note or "No evidence" in note for note in report.public.notes)
            moved = card_movement(
                *_window_rows(field),
                "Basalt Monolith",
            )
            assert moved.supporting_lists >= 8
            assert moved.supporting_events >= 4
    assert scores == [4, 6, 8, "withdrawn", "withdrawn"]
    corpus.close()


def _window_rows(field: FieldContext):
    from cedh_brain.pulse.lists import iter_registrations
    from cedh_brain.pulse.windows import adjacent_windows

    previous_w, recent_w = adjacent_windows(field.as_of_unix)
    previous = iter_registrations(field.snapshot, field.commander_key, window=previous_w, complete_only=True)
    recent = iter_registrations(field.snapshot, field.commander_key, window=recent_w, complete_only=True)
    return previous, recent


def test_duplicate_origins_count_once(tmp_path):
    corpus = Corpus(tmp_path / "pulse.duckdb")
    import_until(corpus, BATCH1)
    extraction, _extractor = extract(corpus, BATCH1)
    claims = surviving_claims(
        corpus,
        audience="owner",
        as_of=BATCH1,
        extraction=extraction,
        commander_key="Kinnan, Bonder Prodigy",
    )
    echoes = [claim for claim in claims if claim.relation == "echoes"]
    origins = {claim.origin_group for claim in claims if claim.proposition_type == "reported test" and claim.relation != "echoes"}
    assert len(echoes) == 2
    assert len(origins) == 1
    report = core_report(corpus, FieldContext(oracle=ORACLE), as_of=BATCH1, extraction=extraction)
    assert swap_topic(report).origins == 1
    corpus.close()


def test_correction_replaces_its_contribution(tmp_path):
    corpus = Corpus(tmp_path / "pulse.duckdb")
    import_until(corpus, BATCH1)
    extraction, _extractor = extract(corpus, BATCH1)
    before = core_report(corpus, FieldContext(oracle=ORACLE), as_of=BATCH1, extraction=extraction)
    assert any(games == 6 for _origin, games in swap_topic(before).games_by_origin)
    edited = BATCH1 + timedelta(hours=1)
    corrected = "Kinnan list A: cut Thran Dynamo for Basalt Monolith. Earlier activations in four games."
    for message_id in ("M1", "M2", "M3"):
        apply_correction(corpus, "s1-brew", "C-brew", message_id, corrected, edited_at=edited)
    extraction, _extractor = extract(corpus, edited)
    after = core_report(corpus, FieldContext(oracle=ORACLE), as_of=edited, extraction=extraction)
    games = [games for _origin, games in swap_topic(after).games_by_origin]
    assert 4 in games
    assert 6 not in games
    claims = surviving_claims(corpus, audience="owner", as_of=edited, extraction=extraction)
    spans = [citation.span for claim in claims for citation in claim.citations]
    assert any("four games" in span for span in spans)
    assert all("six games" not in span for span in spans)
    assert {citation.revision for claim in claims for citation in claim.citations if citation.message_id == "M1"} == {2}
    corpus.close()


def test_new_ban_overrides_ranking_and_invalidates_the_line(tmp_path):
    corpus = Corpus(tmp_path / "pulse.duckdb")
    as_of = BATCH1 + timedelta(hours=96)
    import_until(corpus, as_of)
    extraction, _extractor = extract(corpus, as_of)
    field = field_context(tmp_path / "field.duckdb", as_of, banned=("Basalt Monolith",))
    report = core_report(corpus, field, as_of=as_of, extraction=extraction)
    topic = swap_topic(report)
    assert topic.rules == "invalidated"
    assert any(check.verdict == "contradicted" and "ban" in check.reason.lower() for check in topic.checks)
    assert topic.field_change is False
    corpus.close()


def test_revocation_at_plus_97h_takes_effect_before_the_next_batch(tmp_path):
    corpus = Corpus(tmp_path / "pulse.duckdb")
    batch3 = BATCH1 + timedelta(hours=96)
    revoke_at = BATCH1 + timedelta(hours=97)
    next_batch = BATCH1 + timedelta(hours=144)
    import_until(corpus, batch3)
    extraction, _extractor = extract(corpus, batch3)
    field = field_context(tmp_path / "field.duckdb", batch3)
    live = core_report(corpus, field, as_of=batch3, extraction=extraction)
    assert swap_topic(live).attention == 8
    result = revoke_scope(corpus, "s1-brew", as_of=revoke_at, field_ctx=field)
    assert result.withdrawn_messages >= 6
    hidden = core_report(corpus, field, as_of=revoke_at)
    assert hidden.citations == ()
    assert hidden.attention is None
    assert hidden.public.cards == live.public.cards
    later = core_report(corpus, field, as_of=next_batch)
    assert later.citations == ()
    assert revoke_at < next_batch
    grant = next(item for item in corpus.grants() if item.scope_id == "s1-brew")
    assert grant.enabled is False
    corpus.close()


def test_core_reports_do_not_depend_on_the_graph(tmp_path):
    import cedh_brain.pulse.synthesis as synthesis

    source = inspect.getsource(synthesis)
    assert "networkx" not in source
    assert "cedh_brain.pulse.graph" not in source
    corpus = Corpus(tmp_path / "pulse.duckdb")
    import_until(corpus, BATCH1)
    extraction, _extractor = extract(corpus, BATCH1)
    report = core_report(corpus, FieldContext(oracle=ORACLE), as_of=BATCH1, extraction=extraction)
    assert report.graph_used is False
    assert swap_topic(report).attention == 4
    corpus.close()
