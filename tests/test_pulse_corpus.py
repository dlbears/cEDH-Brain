"""PR 5: typed fixture ingestion, FTS staleness and chunk invalidation."""
from datetime import UTC, datetime
from pathlib import Path

from cedh_brain.pulse.corpus import Corpus
from tests.pulse_support import FIXTURE, load_fixture, open_corpus, primed_corpus

ROOT = Path(__file__).resolve().parents[1]


def test_typed_fixtures_import_into_duckdb_without_touching_the_tournament_archive(tmp_path):
    before = (ROOT / "tournaments.duckdb").stat().st_mtime_ns
    corpus = open_corpus(tmp_path)
    result = corpus.import_fixture(FIXTURE)
    messages = corpus.messages()
    assert result.inserted == 12
    assert {message.message_id for message in messages} >= {"M1", "M2", "M3", "P1", "R1", "S2M1"}
    assert all(corpus.con.execute("SELECT author_ref FROM message_context WHERE message_id = 'M1'").fetchone()[0] is None for _ in [0])
    assert corpus.live_chunks()
    assert (ROOT / "tournaments.duckdb").stat().st_mtime_ns == before
    corpus.close()


def test_default_fts_is_static_and_goes_stale_on_insert_edit_and_delete(tmp_path):
    corpus, _payload, _encoder = primed_corpus(tmp_path)
    assert corpus.fts_is_fresh()
    before_ids = set(corpus.fts_document_ids("s1-brew"))
    assert before_ids

    inserted = corpus.upsert_message(
        {
            "scope_id": "s1-brew",
            "server_id": "S1",
            "channel_id": "C-brew",
            "message_id": "M-new",
            "sent_at": "2026-12-18T18:00:00Z",
            "expires_at": "2026-12-25T18:00:00Z",
            "revision": 1,
            "body": "A unique zircon token appears only after the batch.",
        }
    )
    assert inserted.inserted == 1
    assert corpus.fts_is_fresh() is False
    assert set(corpus.fts_document_ids("s1-brew")) == before_ids
    assert "zircon" not in " ".join(corpus.chunk_text(chunk_id) for chunk_id in before_ids).lower()

    corpus.rebuild_fts()
    assert corpus.fts_is_fresh()
    after_insert = set(corpus.fts_document_ids("s1-brew"))
    assert after_insert != before_ids
    assert any("zircon" in corpus.chunk_text(chunk_id).lower() for chunk_id in after_insert)

    edited = corpus.edit_message(
        "s1-brew",
        "C-brew",
        "M-alias",
        "Kinnan players now ask about Mana Crypt instead.",
        edited_at=datetime(2026, 12, 18, 19, 0, tzinfo=UTC),
    )
    assert edited.updated == 1
    assert corpus.fts_is_fresh() is False
    stale_docs = corpus.con.execute("SELECT body FROM chunk_fts_s1_brew").fetchall()
    assert any("Basalt is worth the slot" in row[0] for row in stale_docs)

    corpus.rebuild_fts()
    fresh_docs = " ".join(row[0] for row in corpus.con.execute("SELECT body FROM chunk_fts_s1_brew").fetchall())
    assert "Mana Crypt" in fresh_docs
    assert "Basalt is worth the slot" not in fresh_docs

    deleted = corpus.delete_message("s1-brew", "C-brew", "M-new")
    assert deleted.withdrawn == 1
    assert corpus.fts_is_fresh() is False
    stale_after_delete = " ".join(row[0] for row in corpus.con.execute("SELECT body FROM chunk_fts_s1_brew").fetchall())
    assert "zircon" in stale_after_delete.lower()

    corpus.rebuild_fts()
    rebuilt = " ".join(row[0] for row in corpus.con.execute("SELECT body FROM chunk_fts_s1_brew").fetchall())
    assert "zircon" not in rebuilt.lower()
    corpus.close()


def test_fts_refresh_survives_restart(tmp_path):
    corpus, _payload, _encoder = primed_corpus(tmp_path)
    path = corpus.path
    ids = corpus.fts_document_ids("s1-cards")
    corpus.close()

    reopened = Corpus(path)
    reopened.con.execute("LOAD fts")
    assert reopened.fts_is_fresh()
    assert reopened.fts_document_ids("s1-cards") == ids
    bodies = " ".join(row[0] for row in reopened.con.execute("SELECT body FROM chunk_fts_s1_cards").fetchall())
    assert "Basalt Monolith" in bodies
    reopened.close()


def test_changed_parent_invalidates_only_affected_chunks(tmp_path):
    corpus, _payload, encoder = primed_corpus(tmp_path)
    from cedh_brain.pulse.retrieval import index_embeddings

    parent_chunks = set(corpus.chunks_for_message("s1-thread", "T-basalt", "P1"))
    reply_chunks = set(corpus.chunks_for_message("s1-thread", "T-basalt", "R1"))
    unrelated = set(corpus.chunks_for_message("s1-thread", "T-basalt", "U1"))
    brew = {chunk.chunk_id for chunk in corpus.live_chunks("s1-brew")}
    assert parent_chunks
    assert reply_chunks == parent_chunks
    assert unrelated.isdisjoint(parent_chunks)
    before_vectors = corpus.vector_count(encoder.fingerprint)
    unrelated_hashes = {corpus.get_chunk(chunk_id).text_hash for chunk_id in unrelated | brew}

    result = corpus.edit_message(
        "s1-thread",
        "T-basalt",
        "P1",
        "Testing Basalt Monolith in Kinnan, revised plan.",
        edited_at=datetime(2026, 12, 18, 18, 0, tzinfo=UTC),
    )
    dirty = set(result.dirty_chunks)
    assert dirty == parent_chunks
    assert dirty.isdisjoint(unrelated)
    assert dirty.isdisjoint(brew)
    for chunk_id in unrelated | brew:
        chunk = corpus.get_chunk(chunk_id)
        assert chunk is not None and chunk.withdrawn is False
        assert chunk.text_hash in unrelated_hashes
    index_embeddings(corpus, encoder)
    assert corpus.vector_count(encoder.fingerprint) <= before_vectors + 4
    corpus.close()


def test_reimporting_the_same_fixture_is_a_no_op(tmp_path):
    corpus = open_corpus(tmp_path)
    first = corpus.import_fixture(load_fixture())
    second = corpus.import_fixture(load_fixture())
    assert first.inserted == 12
    assert second.inserted == 0
    assert second.updated == 0
    assert second.unchanged == 12
    assert corpus.revision() == first.revision
    corpus.close()
