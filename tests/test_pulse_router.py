"""PR 8: question router, exact counts, cited text, comparisons, multi-hop, scope."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from cedh_brain.pulse.graph import ClaimGraph
from cedh_brain.pulse.lists import inclusion, iter_registrations
from cedh_brain.pulse.query import QueryContext, answer_question
from cedh_brain.pulse.router import classify, route_question
from cedh_brain.pulse.windows import trailing
from cedh_brain.store.decks import DeckStore
from tests.pulse_support import complete_cards, kinnan_deck, primed_corpus, snapshot_of, standing, tournament

QUESTIONS = json.loads((Path(__file__).parent / "fixtures" / "pulse" / "pr8" / "questions.json").read_text())
AS_OF = QUESTIONS["as_of"]
KINNAN = "Kinnan, Bonder Prodigy"
SPELLBOOK = json.loads((Path(__file__).parent / "fixtures" / "pulse" / "pr4" / "spellbook-v1.json").read_text())


def field_snapshot(tmp_path):
    started = AS_OF - 7 * 86400
    rows = []
    for index in range(10):
        cards = ["Sol Ring", "Mana Vault"]
        if index < 4:
            cards.append("Basalt Monolith")
        if index < 2:
            cards.append("Thran Dynamo")
        if index == 0:
            cards.append("Rok-Tahk, Budding Scientist")
        rows.append(standing(f"p{index}", (KINNAN,), complete_cards(*cards), player_id=f"p{index}"))
    filler = [standing(f"f{i}", ("Filler Commander",), complete_cards("Sol Ring"), player_id=f"f{i}") for i in range(22)]
    event = tournament("e1", started, rows + filler, size=32)
    return snapshot_of(tmp_path / "field.jsonl.gz", [event])


def context_for(tmp_path, *, chat=True, graph=False, decks=None):
    snapshot = field_snapshot(tmp_path)
    corpus = encoder = None
    if chat:
        corpus, _payload, encoder = primed_corpus(tmp_path)
    claim_graph = None
    if graph:
        claim_graph = ClaimGraph()
        claim_graph.rebuild(
            [
                {
                    "claim_id": "M1",
                    "chunk_id": "chunk-M1",
                    "scope_id": "s1-brew",
                    "commander_ids": [KINNAN],
                    "oracle_ids": ["oid-basalt"],
                    "cut_card": "Thran Dynamo",
                    "add_card": "Basalt Monolith",
                    "predicate": "cut Thran Dynamo for Basalt Monolith",
                    "stance": "support",
                    "relation": "supports",
                    "citations": [{"scope_id": "s1-brew", "message_id": "M1", "span": "Basalt Monolith", "revision": 1}],
                    "variant": "list-a",
                    "role": "ramp",
                    "combo": "kinnan-basalt",
                    "rules_revision": "cr-2026-12",
                }
            ]
        )
    return QueryContext(
        snapshot=snapshot,
        audience="owner",
        as_of=AS_OF,
        corpus=corpus,
        encoder=encoder,
        decks=decks,
        spellbook=SPELLBOOK,
        graph=claim_graph,
        min_players=32,
    )


def test_router_classifies_the_four_question_types_and_honours_override():
    assert classify("How often did Kinnan run Basalt last month?") == "sql"
    assert classify("Where did people test cutting Dynamo?") == "text"
    assert classify("Compare my deck with the nearest variant") == "compare"
    assert classify("Which variants lose a line if this piece is cut, and why?") == "multihop"
    assert classify("How often did Kinnan run Basalt last month?", "text") == "text"
    routed = route_question({"question": "How often did Kinnan run Basalt last month?", "watch": KINNAN})
    assert routed.route == "sql" and routed.card == "Basalt Monolith"


def test_raw_sql_and_model_tools_are_rejected():
    try:
        route_question({"question": "SELECT * FROM regs"})
        raise AssertionError("raw SQL must be rejected")
    except ValueError:
        pass
    try:
        route_question({"question": "How often did Kinnan run Basalt last month?", "sql": "SELECT 1"})
        raise AssertionError("sql field must be rejected")
    except ValueError:
        pass


def test_sql_route_returns_exact_counts(tmp_path):
    ctx = context_for(tmp_path, chat=False)
    rows = iter_registrations(ctx.snapshot, KINNAN, window=trailing(AS_OF, 28), min_players=32, complete_only=True)
    expected = inclusion(rows, "Basalt Monolith")
    payload = answer_question(
        {"question": "How often did Kinnan run Basalt Monolith last month?", "watch": KINNAN, "as_of": AS_OF},
        ctx,
    )
    assert payload["route"] == "sql"
    assert payload["facts"][0]["counted"] == expected[0]
    assert payload["facts"][0]["denominator"] == expected[1]
    assert payload["citations"]
    assert f"{expected[0]}/{expected[1]}" in payload["answer"]


def test_text_route_cites_authorized_evidence_and_hides_forbidden_scopes(tmp_path):
    ctx = context_for(tmp_path, chat=True)
    payload = answer_question(
        {"question": "Where did people test cutting Dynamo?", "watch": KINNAN, "as_of": int(datetime(2026, 12, 20, 18, tzinfo=UTC).timestamp())},
        ctx,
    )
    assert payload["route"] == "text"
    assert payload["citations"]
    scopes = {item["scope_id"] for item in payload["citations"]}
    assert "s3-expired" not in scopes
    assert all(item.get("span") and item.get("message_id") for item in payload["citations"])
    leaked = answer_question(
        {
            "question": "Where did people test cutting Dynamo?",
            "watch": KINNAN,
            "as_of": int(datetime(2026, 12, 20, 18, tzinfo=UTC).timestamp()),
            "scope_ids": ["s3-expired", "s2-rogsi"],
        },
        ctx,
    )
    assert all(item["scope_id"] != "s3-expired" for item in leaked["citations"])
    ctx.corpus.close()


def test_caller_cannot_escalate_scope_or_audience(tmp_path):
    ctx = context_for(tmp_path, chat=True)
    payload = answer_question(
        {
            "question": "Where did people test Basalt Monolith?",
            "watch": KINNAN,
            "as_of": int(datetime(2026, 12, 20, 18, tzinfo=UTC).timestamp()),
            "scope_ids": ["s1-brew", "not-a-scope", "s3-expired"],
            "audience": "admin",
        },
        ctx,
    )
    assert all(item["scope_id"] == "s1-brew" for item in payload["citations"])
    ctx.corpus.close()


def test_compare_route_works_with_zero_decks_and_with_a_saved_version(tmp_path):
    ctx = context_for(tmp_path, chat=False)
    bare = answer_question({"question": "Compare Kinnan with the field", "watch": KINNAN, "as_of": AS_OF, "mode": "compare"}, ctx)
    assert bare["route"] == "compare"
    assert bare["facts"][0]["commander_key"] == KINNAN
    store = DeckStore(tmp_path / "decks")
    created = store.create("Mine", kinnan_deck())
    ctx.decks = store
    saved = answer_question(
        {"question": "Personal report for my deck against Kinnan", "watch": KINNAN, "deck": created.deck_id, "as_of": AS_OF},
        ctx,
    )
    assert saved["report"]["standard_inclusions_missing"] is not None
    assert "unusual_slots" in saved["report"]
    assert saved["report"]["reversible_tests"] is not None


def test_multihop_route_cites_hops_and_refuses_finish_claims(tmp_path):
    ctx = context_for(tmp_path, chat=True, graph=True)
    payload = answer_question(
        {
            "question": "Which variants lose a line if Basalt Monolith is cut, and why?",
            "watch": KINNAN,
            "as_of": int(datetime(2026, 12, 20, 18, tzinfo=UTC).timestamp()),
        },
        ctx,
    )
    assert payload["route"] == "multihop"
    assert payload["citations"]
    finishes = answer_question(
        {"question": "Did the proposed change improve finishes?", "watch": KINNAN, "as_of": AS_OF},
        ctx,
    )
    assert finishes["facts"][0]["finishes"]["verdict"] == "insufficient"
    ctx.corpus.close()


def test_frozen_sixty_questions_meet_route_and_retrieval_gates(tmp_path):
    ctx = context_for(tmp_path, chat=True, graph=True)
    as_of_text = int(datetime(2026, 12, 20, 18, tzinfo=UTC).timestamp())
    rows = iter_registrations(ctx.snapshot, KINNAN, window=trailing(AS_OF, 28), min_players=32, complete_only=True)
    for item in QUESTIONS["sql"]:
        payload = answer_question({"question": item["question"], "watch": item["watch"], "as_of": AS_OF}, ctx)
        assert payload["route"] == "sql", item["id"]
        counted, denominator = inclusion(rows, item["card"])
        assert payload["facts"][0]["counted"] == counted
        assert payload["facts"][0]["denominator"] == denominator
        assert payload["citations"]
    recalled = 0
    answerable = 0
    for item in QUESTIONS["text"]:
        payload = answer_question({"question": item["question"], "watch": item["watch"], "as_of": as_of_text}, ctx)
        assert payload["route"] == "text", item["id"]
        assert payload["citations"], item["id"]
        assert all(cite["scope_id"] not in QUESTIONS["forbidden_scopes"] for cite in payload["citations"])
        found = {cite["message_id"] for cite in payload["citations"]}
        answerable += 1
        if found & set(item["evidence"]):
            recalled += 1
        for cite in payload["citations"]:
            message = ctx.corpus.get_message(cite["scope_id"], cite["channel_id"], cite["message_id"])
            assert message is not None and not message.withdrawn
            assert cite["span"]
    assert recalled / answerable >= 0.9
    for item in QUESTIONS["compare"]:
        payload = answer_question({"question": item["question"], "watch": item["watch"], "as_of": AS_OF, "mode": "compare"}, ctx)
        assert payload["route"] == "compare", item["id"]
        assert payload["citations"]
    for item in QUESTIONS["multihop"]:
        payload = answer_question({"question": item["question"], "watch": item["watch"], "as_of": as_of_text}, ctx)
        assert payload["route"] == "multihop", item["id"]
        assert payload["citations"]
    ctx.corpus.close()
