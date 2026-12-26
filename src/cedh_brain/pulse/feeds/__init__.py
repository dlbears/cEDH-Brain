"""Authorized result-feed adapters used by the 48-hour Pulse refresh."""

from cedh_brain.pulse.feeds.edhtop16 import EdhTop16Adapter
from cedh_brain.pulse.feeds.topdeck import TopDeckAdapter

__all__ = ["EdhTop16Adapter", "TopDeckAdapter"]
