"""Commander intelligence: archive histories, result refresh, rules watch and cited retrieval.

The unit of memory is a commander or partner pair. Saved decks are optional.
"""
from __future__ import annotations

from cedh_brain.pulse.corpus import Corpus, CorpusError
from cedh_brain.pulse.extraction import Extractor, FakeGrokProvider
from cedh_brain.pulse.retrieval import SearchScope, load_local_encoder, search

FILTER_VERSION = "pulse-1"

__all__ = [
    "Corpus",
    "CorpusError",
    "Extractor",
    "FILTER_VERSION",
    "FakeGrokProvider",
    "SearchScope",
    "load_local_encoder",
    "search",
]
