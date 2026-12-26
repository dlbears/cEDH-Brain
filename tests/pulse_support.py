"""Shared Pulse test helpers. Nothing here contacts a network."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from cedh_brain.deck import CardEntry, Deck
from cedh_brain.pulse.corpus import Corpus
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider, default_fake_responder
from cedh_brain.pulse.retrieval import FixtureEncoder, SearchScope, fixture_encoder_from_payload, index_embeddings
from cedh_brain.snapshot import Snapshot, Standing, Tournament

KINNAN = ("Kinnan, Bonder Prodigy",)
ROGSI = ("Rograkh, Son of Rohgahh", "Silas Renn, Seeker Adept")
BLUE_FARM = ("Kraum, Ludevic's Opus", "Tymna the Weaver")

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pulse" / "typed-messages.json"
AS_OF = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)


def standing(player, commanders, cards, *, wins=2, draws=0, losses=1, player_id=None):
    packed = tuple((name, None, count) for name, count in cards)
    return Standing(player, player_id or player, wins, draws, losses, tuple(commanders), packed, 1)


def complete_cards(*names):
    """A 99-card main deck for a one-commander list: named cards once, Forests fill the rest."""
    cards = [(name, 1) for name in names]
    need = 99 - sum(count for _, count in cards)
    return tuple(cards + [("Forest", max(need, 0))])


def tournament(tid, started_at, standings, *, name=None, size=None):
    rows = tuple(standings)
    if size is not None and len(rows) < size:
        filler = [
            standing(f"fill-{tid}-{i}", ("Filler Commander",), complete_cards("Sol Ring"), player_id=f"fill-{tid}-{i}")
            for i in range(size - len(rows))
        ]
        rows = rows + tuple(filler)
    return Tournament(tid, name or tid, started_at, 0, rows, frozenset(), True)


def snapshot_of(path: Path, tournaments) -> Snapshot:
    return Snapshot(path, tournaments)


def kinnan_deck(name_cards=None) -> Deck:
    cards = name_cards or ("Sol Ring", "Mana Vault", "Basalt Monolith")
    entries = [CardEntry(card, 1, "main") for card in cards]
    remaining = 99 - len(entries)
    entries.append(CardEntry("Forest", remaining, "main"))
    return Deck((CardEntry("Kinnan, Bonder Prodigy", 1, "commander"),), tuple(entries))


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
