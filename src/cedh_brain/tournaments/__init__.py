"""The tournament database: archived pages and the standings read from them."""

from cedh_brain.tournaments.archive import Database
from cedh_brain.tournaments.load import read_tournaments

__all__ = ["Database", "read_tournaments"]
