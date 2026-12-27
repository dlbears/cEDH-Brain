"""PR 5: scoped BM25, exact aliases, paraphrase retrieval and lexical fallback."""
from cedh_brain.pulse.retrieval import index_embeddings, search
from tests.pulse_support import CountingEncoder, owner_scope, primed_corpus


def test_exact_card_name_and_alias_hits_include_citations(tmp_path):
    corpus, _payload, encoder = primed_corpus(tmp_path)
    named = search(corpus, "Basalt Monolith", owner_scope(requested_scopes=("s1-brew",)), encoder=encoder)
    assert named.hits
    assert named.lexical_mode == "bm25"
    assert all(hit.citations for hit in named.hits)
    assert any("Basalt Monolith" in hit.text or "Basalt" in hit.text for hit in named.hits)
    assert all(citation.scope_id == "s1-brew" for hit in named.hits for citation in hit.citations)
    assert all(citation.message_id and citation.span for hit in named.hits for citation in hit.citations)

    alias = search(corpus, "Basalt", owner_scope(requested_scopes=("s1-brew", "s1-cards")), encoder=encoder)
    assert any("Basalt" in hit.text for hit in alias.hits)
    corpus.close()


def test_paraphrase_query_uses_local_embeddings_and_citations(tmp_path):
    corpus, _payload, encoder = primed_corpus(tmp_path)
    result = search(
        corpus,
        "faster colorless mana after swapping out the three-mana rock",
        owner_scope(requested_scopes=("s1-brew",)),
        encoder=encoder,
    )
    assert result.semantic_mode == "exact-cosine"
    assert result.hits
    assert any("Basalt Monolith" in hit.text for hit in result.hits)
    assert all(hit.citations for hit in result.hits)
    corpus.close()


def test_scope_is_enforced_before_retrieval(tmp_path):
    corpus, _payload, encoder = primed_corpus(tmp_path)
    brew = search(corpus, "Basalt Monolith", owner_scope(requested_scopes=("s1-brew",)), encoder=encoder)
    assert brew.hits
    assert all(hit.scope_id == "s1-brew" for hit in brew.hits)
    assert all("RogSi" not in hit.text for hit in brew.hits)

    leaked = search(corpus, "Basalt Monolith", owner_scope(requested_scopes=("s2-rogsi",)), encoder=encoder)
    assert leaked.hits
    assert all(hit.scope_id == "s2-rogsi" for hit in leaked.hits)

    expired = search(corpus, "Basalt Monolith", owner_scope(requested_scopes=("s3-expired",)), encoder=encoder)
    assert expired.hits == ()

    other_audience = search(corpus, "Basalt Monolith", owner_scope(audience="public"), encoder=encoder)
    assert other_audience.hits == ()
    corpus.close()


def test_stale_fts_falls_back_to_scoped_sql_and_marks_reduced_coverage(tmp_path):
    corpus, _payload, encoder = primed_corpus(tmp_path)
    corpus.upsert_message(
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
    result = search(corpus, "zircon", owner_scope(requested_scopes=("s1-brew",)), encoder=encoder)
    assert result.lexical_mode == "sql-fallback"
    assert result.coverage == "reduced"
    assert any("zircon" in hit.text.lower() for hit in result.hits)
    corpus.close()


def test_missing_encoder_serves_lexical_results_only(tmp_path):
    corpus, _payload, _encoder = primed_corpus(tmp_path)
    result = search(corpus, "Basalt Monolith", owner_scope(requested_scopes=("s1-brew",)), encoder=None)
    assert result.semantic_mode == "absent"
    assert result.hits
    assert all("semantic" not in hit.branches for hit in result.hits)
    paraphrase = search(
        corpus,
        "faster colorless mana after swapping out the three-mana rock",
        owner_scope(requested_scopes=("s1-brew",)),
        encoder=None,
    )
    assert paraphrase.semantic_mode == "absent"
    corpus.close()


def test_same_input_twice_creates_zero_extra_embeddings(tmp_path):
    corpus, payload, encoder = primed_corpus(tmp_path)
    counting = CountingEncoder(encoder)
    first = index_embeddings(corpus, counting)
    second = index_embeddings(corpus, counting)
    corpus.import_fixture(payload)
    third = index_embeddings(corpus, counting)
    assert first == 0
    assert second == 0
    assert third == 0
    assert counting.encoded_texts == 0
    corpus.close()
