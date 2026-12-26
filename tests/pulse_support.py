"""Shared helpers for the PR 5 fixture corpus tests."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider, default_fake_responder
from cedh_brain.pulse.retrieval import FixtureEncoder, SearchScope, fixture_encoder_from_payload, index_embeddings

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "typed-messages.json"
AS_OF = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)


def load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def open_corpus(tmp_path: Path) -> Corpus:
    return Corpus(tmp_path / "pulse.duckdb")


def primed_corpus(tmp_path: Path) -> tuple[Corpus, dict, FixtureEncoder]:
    payload = load_fixture()
    corpus = open_corpus(tmp_path)
    corpus.import_fixture(payload)
    corpus.rebuild_fts()
    encoder = fixture_encoder_from_payload(payload)
    index_embeddings(corpus, encoder)
    return corpus, payload, encoder


def owner_scope(**overrides) -> SearchScope:
    values = {"audience": "owner", "as_of": AS_OF}
    values.update(overrides)
    return SearchScope(**values)


class CountingEncoder:
    def __init__(self, inner: FixtureEncoder):
        self.inner = inner
        self.fingerprint = inner.fingerprint
        self.encoded_texts = 0
        self.calls = 0

    def wordpieces(self, text: str) -> list[str]:
        return self.inner.wordpieces(text)

    def encode(self, texts):
        self.calls += 1
        self.encoded_texts += len(texts)
        return self.inner.encode(texts)


def fake_extractor(corpus: Corpus, responder=default_fake_responder) -> tuple[Extractor, FakeGrokProvider]:
    provider = FakeGrokProvider(responder)
    return Extractor(corpus, provider), provider
